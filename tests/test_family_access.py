"""Cloudflare Access identity, family roles, and posting rules."""
import asyncio
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from vbhub.access import AccessDenied, CloudflareAccess
from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.render import grid_to_text
from vbhub.store import Store

TEAM, AUD = "ourfamily.cloudflareaccess.com", "aud-tag-123"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwks(key=KEY, kid="k1"):
    pub = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    pub.update(kid=kid, alg="RS256", use="sig")
    return {"keys": [pub]}


def token(email, key=KEY, kid="k1", aud=AUD, iss=f"https://{TEAM}", exp=3600):
    now = int(time.time())
    return jwt.encode({"email": email, "aud": [aud], "iss": iss, "iat": now, "exp": now + exp},
                      key, algorithm="RS256", headers={"kid": kid})


def cf_http(fetches):
    def handler(req):
        fetches.append(str(req.url))
        return httpx.Response(200, json=jwks())
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------ verification ----
def verify(tok):
    return asyncio.run(CloudflareAccess(TEAM, AUD, cf_http([])).verify(tok))


def test_valid_token():
    assert verify(token("alex@example.com"))["email"] == "alex@example.com"


@pytest.mark.parametrize("bad", [
    lambda: token("x@example.com", aud="someone-elses-app"),
    lambda: token("x@example.com", iss="https://evil.cloudflareaccess.com"),
    lambda: token("x@example.com", exp=-120),
    lambda: token("x@example.com", key=OTHER),            # forged: right kid, wrong signing key
    lambda: token("x@example.com", kid="nope"),
    lambda: "not-a-jwt",
])
def test_bad_tokens_rejected(bad):
    with pytest.raises(AccessDenied) as e:
        verify(bad())
    assert e.value.status == 401


def test_keys_are_cached():
    fetches = []
    cf = CloudflareAccess(TEAM, AUD, cf_http(fetches))
    for _ in range(3):
        asyncio.run(cf.verify(token("alex@example.com")))
    assert fetches == [f"https://{TEAM}/cdn-cgi/access/certs"]


# ------------------------------------------------------------- the app ----
@pytest.fixture
def app_env(tmp_path, monkeypatch):
    (tmp_path / "family.json").write_text(json.dumps({
        "people": [
            {"email": "dad@example.com", "name": "Dad", "role": "admin"},
            {"email": "alex@example.com", "name": "Alex", "color": "orange"},
            {"email": "grounded@example.com", "name": "Sam", "paused": True},
        ],
        "limits": {"max_per_hour": 3, "min_gap_seconds": 0, "blocked_words": ["bananas"]},
    }))
    monkeypatch.setenv("VBHUB_FAMILY_FILE", str(tmp_path / "family.json"))
    monkeypatch.setenv("VBHUB_CF_TEAM_DOMAIN", TEAM)
    monkeypatch.setenv("VBHUB_CF_AUD", AUD)
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "")
    s = Settings(driver="virtual", min_interval=0.01, token="local-secret", plugins=[])
    d = VirtualDriver(echo=False)
    app = create_app(s, driver=d, store=Store(":memory:"), background=False, http=cf_http([]))
    with TestClient(app) as c:
        yield c, d, app


def cf(email):
    return {"Cf-Access-Jwt-Assertion": token(email), "Cf-Ray": "abc123"}


def test_cloudflare_requests_must_be_signed(app_env):
    c, _, _ = app_env
    assert c.get("/family/me", headers={"Cf-Ray": "abc"}).status_code == 401
    assert c.get("/status", headers={"Cf-Ray": "abc", "Authorization": "Bearer local-secret"}).status_code == 401
    assert c.get("/family/me", headers=cf("stranger@example.com")).status_code == 403
    r = c.get("/family/me", headers=cf("grounded@example.com"))
    assert r.status_code == 403 and "paused" in r.json()["detail"]


def test_roles(app_env):
    c, _, _ = app_env
    alex = cf("alex@example.com")
    assert c.get("/family/me", headers=alex).json()["name"] == "ALEX"
    for method, path in [("get", "/status"), ("get", "/plugins"), ("post", "/quiet"), ("delete", "/queue")]:
        assert getattr(c, method)(path, headers=alex).status_code == 403
    assert c.post("/message", headers=alex, json={"text": "hi"}).status_code == 403
    assert c.get("/status", headers=cf("dad@example.com")).json()["you"] == {"name": "DAD", "via": "cloudflare"}
    assert c.get("/status", headers={"Authorization": "Bearer local-secret"}).status_code == 200   # home network
    assert c.get("/status").status_code == 401


def test_posting_signs_and_shows(app_env):
    c, d, _ = app_env
    alex = cf("alex@example.com")
    pv = c.post("/family/preview", headers=alex, json={"text": "Home by 6"}).json()
    assert grid_to_text([pv["grid"][5]]) == "■ -ALEX" and pv["grid"][5][-7] == 64   # orange tile, right aligned
    r = c.post("/family/post", headers=alex, json={"text": "Home by 6"}).json()
    time.sleep(0.15)
    assert "HOME BY 6" in grid_to_text(d.grid) and "ALEX" in grid_to_text(d.grid)
    me = c.get("/family/me", headers=alex).json()
    assert me["posts"][0]["id"] == r["id"] and me["posts"][0]["state"] == "showing"
    hist = c.get("/history", headers={"Authorization": "Bearer local-secret"}).json()
    assert hist[0]["source"] == "family:alex"


def test_house_rules(app_env):
    c, _, app = app_env
    alex = cf("alex@example.com")
    long = " ".join(["WORDS"] * 40)
    assert c.post("/family/post", headers=alex, json={"text": long}).status_code == 422
    r = c.post("/family/post", headers=alex, json={"text": "I love bananas"})
    assert r.status_code == 422 and "doesn't allow" in r.json()["detail"]
    for i in range(3):
        assert c.post("/family/post", headers=alex, json={"text": f"post {i}"}).status_code == 200
    r = c.post("/family/post", headers=alex, json={"text": "one more"})
    assert r.status_code == 429 and "3 posts this hour" in r.json()["detail"]
    # admins aren't rate limited
    for i in range(5):
        assert c.post("/family/post", headers=cf("dad@example.com"), json={"text": f"dad {i}"}).status_code == 200


def test_one_waiting_post_each_and_take_it_back(app_env):
    c, _, app = app_env
    app.state.scheduler.last_write_at = 10**12            # freeze the board so posts wait
    alex = cf("alex@example.com")
    a = c.post("/family/post", headers=alex, json={"text": "first"}).json()
    b = c.post("/family/post", headers=alex, json={"text": "second"}).json()
    waiting = [p for p in c.get("/family/me", headers=alex).json()["posts"] if p["state"] == "waiting"]
    assert [p["id"] for p in waiting] == [b["id"]]       # the new one replaced the old
    assert c.delete(f"/family/post/{b['id']}", headers=cf("dad@example.com")).status_code == 404   # not dad's post
    assert c.delete(f"/family/post/{b['id']}", headers=alex).status_code == 200


def test_quiet_hours_make_posts_wait(app_env):
    c, _, app = app_env
    app.state.quiet.set_override(True)
    r = c.post("/family/post", headers=cf("alex@example.com"), json={"text": "night"}).json()
    assert r["state"] == "waiting" and r["quiet"] is True


def test_pages_and_icons(app_env):
    c, _, _ = app_env
    assert "Send to the board" in c.get("/post").text
    assert c.get("/static/post.webmanifest").json()["start_url"] == "/post"
    assert c.get("/static/apple-touch-icon.png").headers["content-type"] == "image/png"
    assert c.get("/static/board.js").status_code == 200
    assert c.get("/static/../api.py").status_code == 404


def test_hub_without_cloudflare_config_refuses_tunnel_traffic(tmp_path, monkeypatch):
    monkeypatch.delenv("VBHUB_CF_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("VBHUB_CF_AUD", raising=False)
    s = Settings(driver="virtual", plugins=[])        # note: no local token either
    with TestClient(create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False)) as c:
        assert c.get("/status").status_code == 200                                 # home network, open
        assert c.get("/status", headers={"Cf-Ray": "abc"}).status_code == 503      # via tunnel: refused


def test_unknown_colors_fall_back():
    from vbhub.access import color_or
    assert color_or("Pink", "violet") == "violet" and color_or("purple", "red") == "violet"
    assert color_or(" Orange ", "red") == "orange" and color_or(None, "blue") == "blue"
    assert color_or("black", "green") == "green"            # invisible on the board
