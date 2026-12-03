"""Attack attempts that must fail. Each one corresponds to a finding from the security review."""
import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from vbhub.access import CloudflareAccess, host_allowed
from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.store import Store


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "")
    s = Settings(driver="virtual", token="s3cret-token", plugins=["health"])
    with TestClient(create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False)) as c:
        yield c


AUTH = {"Authorization": "Bearer s3cret-token"}


def test_dns_rebinding_host_is_refused(client):
    assert client.get("/status", headers={**AUTH, "Host": "rebind.evil.example"}).status_code == 403
    for ok in ("192.168.1.40:8080", "vbhub.local", "localhost:8080", "[fe80::1]:8080"):
        assert client.get("/status", headers={**AUTH, "Host": ok}).status_code == 200, ok


def test_host_allowlist_parsing():
    assert host_allowed("10.0.0.5", set()) and host_allowed("pi.local:8080", set())
    assert host_allowed("board.example.com", {"board.example.com"})
    assert not host_allowed("board.example.com", set()) and not host_allowed("", set())


def test_cross_site_writes_are_refused(client):
    r = client.post("/message", json={"text": "hi"}, headers={**AUTH, "Origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.post("/message", json={"text": "hi"}, headers={**AUTH, "Origin": "http://testserver"}).status_code == 200
    r = client.post("/message", content='{"text":"x"}', headers={**AUTH, "Content-Type": "text/plain"})
    assert r.status_code == 422          # "simple" cross-site bodies aren't parsed as JSON


def test_size_limits(client):
    assert client.post("/message", json={"text": "A " * 40000}, headers=AUTH).status_code == 413
    assert client.post("/message", json={"text": "A" * 1001}, headers=AUTH).status_code == 422
    assert client.post("/message", json={"lines": ["x"] * 7}, headers=AUTH).status_code == 422
    assert client.post("/message", json={"lines": ["x" * 101]}, headers=AUTH).status_code == 422
    big = {"probes": [{"name": "x" * 50, "temp": 1}] * 200}
    assert client.post("/events/health", json=big, headers=AUTH).status_code in (413, 404)


def test_sources_cannot_be_spoofed(client):
    for bad in ("family:alex", "plugin:nfl", "quiet:settle", "<script>", "a" * 41):
        assert client.post("/message", json={"text": "hi", "source": bad}, headers=AUTH).status_code == 422, bad
    assert client.post("/message", json={"text": "hi", "source": "home-assistant"}, headers=AUTH).status_code == 200


def test_token_required_and_wrong_token_rejected(client):
    assert client.get("/status").status_code == 401
    assert client.get("/status", headers={"Authorization": "Bearer s3cret-tokeX"}).status_code == 401
    assert client.get("/status", headers={"Authorization": "s3cret-token"}).status_code == 401


def test_security_headers(client):
    r = client.get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert "frame-ancestors 'none'" in csp
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert "<script>" not in r.text and "<script>" not in client.get("/post").text   # no inline scripts
    assert client.get("/static/panel.js").status_code == 200


def test_unknown_key_ids_cannot_force_repeated_downloads():
    from test_family_access import TEAM, AUD, jwks, token
    fetches = []

    def handler(req):
        fetches.append(1)
        return httpx.Response(200, json=jwks())
    cf = CloudflareAccess(TEAM, AUD, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(cf.verify(token("a@example.com")))
    for i in range(20):
        with pytest.raises(Exception):
            asyncio.run(cf.verify(token("a@example.com", kid=f"made-up-{i}")))
    assert len(fetches) == 1


def test_secrets_never_in_status_or_errors(client):
    blob = json.dumps(client.get("/status", headers=AUTH).json()) + json.dumps(client.get("/health/detail", headers=AUTH).json())
    assert "s3cret-token" not in blob
