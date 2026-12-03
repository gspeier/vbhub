"""Who is making this request?

Two ways in:
  - Through Cloudflare (Tunnel + Access): Cloudflare signs every request with a JWT naming the
    signed-in email. We verify that signature against Cloudflare's published keys, check it's
    for *our* application (AUD) and team (issuer), then look the email up in family.json.
  - On the home network (CLI, Home Assistant, the panel on Wi-Fi): the shared VBHUB_TOKEN, as before.

Safety rule: any request that arrived via Cloudflare must carry a valid Access JWT. If the
tunnel is up but Access isn't configured on the hub, those requests are refused rather than
falling through to the (possibly blank) local token.

Health senders (iPhone Shortcuts posting Apple Health numbers) get a third, narrow kind of identity:
  - Through Cloudflare: a per-person Access *service token*, accepted only by a separate Access app
    covering /events/health (its own AUD tag). Cloudflare puts the token's Client ID in the JWT;
    family.json says whose it is.
  - On the home network: a per-person Health key (Authorization: Bearer <key>).
Either way the identity has role "health": it can post that one person's Health data and nothing
else, and the hub files the data under that person no matter what name the Shortcut sends.

Config:
  VBHUB_CF_TEAM_DOMAIN=yourfamily.cloudflareaccess.com
  VBHUB_CF_AUD=<Application Audience (AUD) tag>
  VBHUB_CF_HEALTH_AUD=<AUD tag of the separate /events/health app>   (optional)
  VBHUB_FAMILY_FILE=family.json
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import jwt
from jwt.algorithms import RSAAlgorithm

from .config import Settings

TILE_COLORS = ["violet", "orange", "blue", "red", "yellow", "green"]
DEFAULT_LIMITS = {
    "hold_seconds": 600,        # how long a family post stays up before the rotation can return
    "max_per_hour": 4,
    "min_gap_seconds": 120,
    "blocked_words": [],
}


SIGN_COLORS = set(TILE_COLORS) | {"white"}


def color_or(color, default: str) -> str:
    """A family member's tile color; anything the board can't show ("pink", typos) gets the default."""
    c = str(color or "").strip().lower()
    c = {"purple": "violet"}.get(c, c)
    return c if c in SIGN_COLORS else default


class AccessDenied(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class Identity:
    email: str
    name: str
    role: str                    # admin | poster | health (Health data only)
    color: str = "violet"
    via: str = "local"           # local | cloudflare

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def slug(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-") or "family"


MIN_KEY = 16


def _health(h) -> dict | None:
    """A person's "health" entry: true, or {"key", "service_token", "goals": {move, exercise, stand}}."""
    if h is True:
        h = {}
    if not isinstance(h, dict):
        return None
    key = str(h.get("key") or "").strip()
    goals = {}
    for k, v in (h.get("goals") if isinstance(h.get("goals"), dict) else {}).items():
        try:
            if k in ("move", "exercise", "stand") and float(v) > 0:
                goals[k] = float(v)
        except (TypeError, ValueError):
            pass                                               # a typo in one goal falls back to the default
    return {"key": key if len(key) >= MIN_KEY else "",          # short keys are ignored, never matched
            "service_token": str(h.get("service_token") or "").strip().lower(),
            "goals": goals}


class Family:
    """family.json, re-read on change so edits apply without a restart."""

    def __init__(self, path: str):
        self.path = Path(path)
        self._mtime = None
        self.people: dict[str, dict] = {}
        self.limits: dict = dict(DEFAULT_LIMITS)

    def _load(self) -> None:
        if not self.path.exists():
            self.people, self.limits, self._mtime = {}, dict(DEFAULT_LIMITS), None
            return
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        data = json.loads(self.path.read_text())
        people = {}
        for i, p in enumerate(data.get("people", [])):
            email = str(p["email"]).strip().lower()
            people[email] = {"name": str(p.get("name") or email.split("@")[0]).upper()[:12],
                             "role": "admin" if p.get("role") == "admin" else "poster",
                             "color": color_or(p.get("color"), TILE_COLORS[i % len(TILE_COLORS)]),
                             "paused": bool(p.get("paused", False)),
                             "health": _health(p.get("health"))}
        self.people, self.limits, self._mtime = people, {**DEFAULT_LIMITS, **data.get("limits", {})}, mtime

    def get(self, email: str) -> dict | None:
        self._load()
        return self.people.get(email.strip().lower())

    def health_people(self) -> list[dict]:
        """People whose Apple Health data may be shown, in family.json order."""
        self._load()
        return [p for p in self.people.values() if p["health"] is not None]

    def by_health_key(self, key: str) -> dict | None:
        self._load()
        found = None
        for p in self.health_people():
            k = p["health"]["key"]
            # compare every key, in constant time, so timing doesn't reveal anything
            if k and hmac.compare_digest(key.encode(), k.encode()):
                found = p
        return found

    def by_service_token(self, client_id: str) -> dict | None:
        cid = client_id.strip().lower()
        return next((p for p in self.health_people() if cid and p["health"]["service_token"] == cid), None)

    def get_limits(self) -> dict:
        self._load()
        return self.limits


class CloudflareAccess:
    def __init__(self, team_domain: str, aud: str | list[str], http: httpx.AsyncClient | None = None):
        self.team = team_domain.removeprefix("https://").rstrip("/")
        self.aud = aud                    # one AUD tag, or several (the main app and the health app)
        self.http = http
        self._keys: dict[str, object] = {}
        self._fetched = 0.0
        self.min_refetch = 60.0   # unknown key IDs can't force more than one download a minute

    async def _fetch_keys(self) -> None:
        r = await self.http.get(f"https://{self.team}/cdn-cgi/access/certs", timeout=10)
        r.raise_for_status()
        self._keys = {k["kid"]: RSAAlgorithm.from_jwk(json.dumps(k)) for k in r.json().get("keys", [])}
        self._fetched = time.time()

    async def verify(self, token: str) -> dict:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            raise AccessDenied(401, "malformed Cloudflare token") from None
        stale = time.time() - self._fetched > 3600
        unknown = kid not in self._keys and time.time() - self._fetched > self.min_refetch
        if not self._keys or stale or unknown:
            await self._fetch_keys()          # keys rotate: refresh hourly, or (throttled) on an unknown key
        key = self._keys.get(kid)
        if key is None:
            raise AccessDenied(401, "Cloudflare token signed with an unknown key")
        try:
            return jwt.decode(token, key=key, algorithms=["RS256"], audience=self.aud,
                              issuer=f"https://{self.team}", leeway=30)
        except jwt.PyJWTError as e:
            raise AccessDenied(401, f"Cloudflare token rejected: {e}") from None


def host_allowed(host_header: str, extra: set[str]) -> bool:
    """Defends against DNS rebinding: a web page on some other domain pointed at the Pi's
    address arrives with that domain in Host. Local requests must name the Pi by IP,
    localhost, a .local name, the Pi's own hostname, or a host in VBHUB_ALLOWED_HOSTS."""
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")]
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    me = socket.gethostname().lower()
    return host in ("localhost", me, f"{me}.local") or host.endswith(".local") or host in extra


class Gatekeeper:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self.settings = settings
        self.allowed_hosts = {h.strip().lower() for h in str(settings.opt("allowed_hosts", "")).split(",") if h.strip()}
        self.family = Family(str(settings.opt("family_file", "family.json")))
        team, aud = settings.opt("cf_team_domain"), settings.opt("cf_aud")
        self.health_aud = str(settings.opt("cf_health_aud") or "").strip()
        auds = [a for a in (aud, self.health_aud) if a]
        self.cf = CloudflareAccess(team, auds, http) if team and aud else None

    @staticmethod
    def _health_identity(person: dict, via: str) -> Identity:
        if person["paused"]:
            raise AccessDenied(403, "this account is paused")
        return Identity(f"health:{person['name'].lower()}", person["name"], "health", person["color"], via)

    async def identify(self, headers, authorization: str | None) -> Identity:
        h = {k.lower(): v for k, v in headers.items()}
        token = h.get("cf-access-jwt-assertion")
        via_cloudflare = bool(token or h.get("cf-ray") or h.get("cf-connecting-ip"))
        if via_cloudflare:
            if not self.cf:
                raise AccessDenied(503, "this hub isn't set up for Cloudflare Access yet (VBHUB_CF_TEAM_DOMAIN, VBHUB_CF_AUD)")
            if not token:
                raise AccessDenied(401, "sign in through Cloudflare Access")
            claims = await self.cf.verify(token)
            email = str(claims.get("email") or "").lower()
            auds = claims.get("aud") or []
            auds = [auds] if isinstance(auds, str) else auds
            if not email and claims.get("common_name"):       # a service token, not a person
                person = self.family.by_service_token(str(claims["common_name"]))
                if not self.health_aud or self.health_aud not in auds or not person:
                    raise AccessDenied(403, "this service token isn't set up for anyone's Health data")
                return self._health_identity(person, "cloudflare")
            if self.settings.opt("cf_aud") not in auds:         # people sign in through the family app only
                raise AccessDenied(403, "sign in through the family link")
            person = self.family.get(email) if email else None
            if not person:
                raise AccessDenied(403, f"{email or 'this account'} isn't on the family list")
            if person["paused"]:
                raise AccessDenied(403, "posting is paused for this account")
            return Identity(email, person["name"], person["role"], person["color"], "cloudflare")
        if not host_allowed(h.get("host", ""), self.allowed_hosts):
            raise AccessDenied(403, "unrecognized host name; add it to VBHUB_ALLOWED_HOSTS if it's yours")
        given = (authorization or "").removeprefix("Bearer ").strip()
        if len(given) >= MIN_KEY and not hmac.compare_digest(given.encode(), (self.settings.token or "").encode()):
            person = self.family.by_health_key(given)
            if person:
                return self._health_identity(person, "local")
        if self.settings.token and not hmac.compare_digest(
                (authorization or "").encode(), f"Bearer {self.settings.token}".encode()):
            raise AccessDenied(401, "missing or invalid bearer token")
        return Identity("local", "HOME", "admin", "green", "local")
