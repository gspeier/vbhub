"""New music from the artists you follow: recent and announced albums, EPs and singles, from
MusicBrainz (free, no key).

  {violet} NEW MUSIC
  THE SMILE
  CUTOUTS
  ALBUM
  OUT FRI OCT 2

One release per screen: anything out in the last 30 days or announced for later. When a new one
shows up it interrupts once (only after the first day, so setting it up doesn't set off a flood).
Live albums and compilations are left out.

  VBHUB_MUSIC_ARTISTS=Radiohead,Taylor Swift,Prince,The Smile
  VBHUB_MUSIC_DAYS=30          how long a release stays on the board after it comes out
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time

from ..render import render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .base import Plugin

API = "https://musicbrainz.org/ws/2/"
HEADERS = {"User-Agent": "vbhub/1.0 (personal Vestaboard hub; https://github.com/gspeier/vbhub)",
           "Accept": "application/json"}
KINDS = {"Album", "EP", "Single"}
SKIP = {"Live", "Compilation", "Remix", "DJ-mix", "Mixtape/Street", "Demo", "Interview", "Audiobook"}
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
log = logging.getLogger("vbhub.releases")


def parse_date(s: str) -> tuple[dt.date, str] | None:
    """MusicBrainz dates can be '2026', '2026-12' or '2026-12-05'. Returns (sortable date, precision)."""
    parts = (s or "").split("-")
    try:
        if len(parts) == 3:
            return dt.date(int(parts[0]), int(parts[1]), int(parts[2])), "day"
        if len(parts) == 2:
            return dt.date(int(parts[0]), int(parts[1]), 1), "month"
        if parts[0]:
            return dt.date(int(parts[0]), 1, 1), "year"
    except ValueError:
        return None
    return None


def when_text(d: dt.date, precision: str, today: dt.date) -> str:
    if precision == "year":
        return f"DUE {d.year}"
    if precision == "month":
        return f"DUE {MONTHS[d.month - 1]} {d.year}" if d.year != today.year else f"DUE IN {MONTHS[d.month - 1]}"
    label = f"{DAYS[d.weekday()]} {MONTHS[d.month - 1]} {d.day}"
    if d > today:
        return f"OUT {label}"
    return "OUT TODAY" if d == today else f"OUT SINCE {label}"


def pick(groups: list[dict], artist: str, today: dt.date, days: int) -> list[dict]:
    out = []
    for g in groups:
        if g.get("primary-type") not in KINDS or SKIP & set(g.get("secondary-types") or []):
            continue
        parsed = parse_date(str(g.get("first-release-date") or ""))
        if not parsed:
            continue
        d, precision = parsed
        end = d if precision == "day" else (dt.date(d.year, 12, 31) if precision == "year"
                                            else (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1))
        if end < today - dt.timedelta(days=days) or d > today + dt.timedelta(days=400):
            continue
        out.append({"id": g.get("id"), "artist": artist.upper(), "title": str(g.get("title") or "").upper(),
                    "kind": g["primary-type"].upper(), "date": d.isoformat(), "precision": precision})
    return out


def release_grid(r: dict, today: dt.date):
    d = dt.date.fromisoformat(r["date"])
    title = render_text(r["title"], rows=2).grid
    head = render_lines(["{violet} NEW MUSIC", r["artist"][:22]], rows=2).grid
    tail = render_lines([r["kind"], when_text(d, r["precision"], today)], rows=2).grid
    return head + title + tail


class ReleasesPlugin(Plugin):
    name = "releases"
    default_interval = 6 * 3600

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.artists = [x.strip() for x in str(self.settings.opt("music_artists", "")).split(",") if x.strip()]
        self.days = int(self.settings.opt("music_days", 30))
        self._i = 0

    def _today(self) -> dt.date:
        return dt.datetime.now(self.settings.zone).date()

    async def _mb(self, path: str, params: dict) -> dict:
        await asyncio.sleep(1.1)                       # MusicBrainz asks for one request a second
        return await self.fetch_json(API + path, {**params, "fmt": "json"}, ttl=3600, headers=HEADERS)

    async def artist_id(self, name: str) -> str | None:
        ids = self.kv("ids", {})
        if name.lower() in ids:
            return ids[name.lower()]
        data = await self._mb("artist", {"query": f'artist:"{name}"', "limit": 5})
        found = data.get("artists") or []
        best = next((a for a in found if str(a.get("name", "")).lower() == name.lower()), found[0] if found else None)
        if not best:
            return None
        ids[name.lower()] = best["id"]
        self.kv_set("ids", ids)
        return best["id"]

    async def releases(self) -> list[dict]:
        """Refreshed twice a day; MusicBrainz is slow on purpose (one call a second)."""
        cached = self.kv("list")
        if cached and time.time() - cached.get("at", 0) < 12 * 3600:
            return cached["items"]
        today, items = self._today(), []
        for name in self.artists:
            try:
                mbid = await self.artist_id(name)
                if not mbid:
                    continue
                data = await self._mb("release-group", {"artist": mbid, "limit": 100})
                items += pick(data.get("release-groups") or [], name, today, self.days)
            except Exception as e:  # noqa: BLE001
                log.warning("releases: %s failed: %s", name, e)
        items.sort(key=lambda r: r["date"], reverse=True)
        self.kv_set("list", {"at": time.time(), "items": items})
        return items

    async def build(self):
        if not self.artists:
            raise ValueError("set VBHUB_MUSIC_ARTISTS")
        items = await self.releases()
        if not items:
            return None
        r = items[self._i % len(items)]
        self._i += 1
        return release_grid(r, self._today())

    async def watch(self):
        if not self.artists:
            return None
        items = await self.releases()
        seen = self.kv("seen")
        ids = [r["id"] for r in items]
        if seen is None:                               # first look: remember, don't announce
            self.kv_set("seen", ids)
            return None
        new = [r for r in items if r["id"] not in seen]
        if not new:
            return None
        self.kv_set("seen", (seen + [r["id"] for r in new])[-300:])
        r = new[0]
        await self.alert(f"New {r['kind'].lower()}: {r['artist'].title()}", r["title"].title())
        return Message(grid=release_grid(r, self._today()), priority=PRIORITIES["normal"], hold_seconds=300,
                       ttl_seconds=6 * 3600, key=f"releases:{r['id']}", animation="slot_machine")
