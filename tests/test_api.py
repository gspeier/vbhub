import re
import time

from fastapi.testclient import TestClient

from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.store import Store


def make(token=None):
    s = Settings(driver="virtual", min_interval=0.01, token=token, plugins=[])
    d = VirtualDriver(echo=False)
    return TestClient(create_app(s, driver=d, store=Store(":memory:"))), d


def test_send_status_history():
    client, d = make()
    with client:
        r = client.post("/message", json={"text": "Hello from the API", "priority": "high"})
        assert r.status_code == 200 and "HELLO" in r.json()["preview"]
        time.sleep(0.2)
        st = client.get("/status").json()
        assert st["current"]["source"] == "api"
        assert len(client.get("/history").json()) == 1
        assert d.writes


def test_validation_and_auth():
    client, _ = make(token="s3cret")
    with client:
        assert client.post("/message", json={"text": "x"}).status_code == 401
        h = {"Authorization": "Bearer s3cret"}
        assert client.post("/message", json={}, headers=h).status_code == 422
        assert client.post("/message", json={"text": "a", "lines": ["b"]}, headers=h).status_code == 422
        assert client.post("/preview", json={"lines": ["OK"]}, headers=h).status_code == 200
        assert client.get("/health").status_code == 200


# ---------------------------------------------------------- control API ----
def test_control_endpoints_and_panel():
    s = Settings(driver="virtual", min_interval=0.01, plugins=["facts", "health"])
    with TestClient(create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False)) as c:
        assert "Write a message" in c.get("/").text
        plugins = {p["name"]: p for p in c.get("/plugins").json()}
        assert plugins["facts"]["rotation"] and plugins["health"]["events"] and plugins["health"]["rotation"]
        assert c.post("/plugins/facts/disable").json()["enabled"] is False
        assert c.get("/rotation").json()["disabled"] == ["facts"]
        c.post("/plugins/facts/enable")
        assert c.post("/plugins/facts/show").json()["shown"]
        assert c.post("/plugins/health/show").json()["shown"] is False    # nothing sent today: skipped
        assert c.post("/rotation/pause").json()["paused"] is True
        assert c.post("/quiet", json={"mode": "quiet"}).json()["active"] is True
        r = c.post("/message", json={"text": "night owl", "priority": "low", "source": "panel-test"}).json()
        assert r["waiting_for_quiet_hours"] is True
        assert c.post("/quiet", json={"mode": "auto"}).json()["override"] is None
        assert "problems" in c.get("/health/detail").json()


# ------------------------------------------------------------------ auto-refresh ----
def test_pages_are_versioned(monkeypatch):
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "")
    s = Settings(driver="virtual", plugins=[])
    with TestClient(create_app(s, driver=VirtualDriver(echo=False), store=Store(":memory:"), background=False)) as c:
        html = c.get("/").text
        v = re.search(r'data-v="([0-9a-f]{10})"', html).group(1)
        assert f'/static/panel.js?v={v}"' in html and f'/static/manifest.webmanifest?v={v}"' in html
        assert f'/static/post.js?v={v}"' in c.get("/post").text
        assert c.get("/status").json()["asset_version"] == v
        assert c.get("/family/me").json()["asset_version"] == v
        r = c.get(f"/static/panel.js?v={v}")
        assert r.status_code == 200 and "max-age=604800" in r.headers["cache-control"]
        assert "no-store" in c.get("/").headers["cache-control"]                # the page itself is never cached


def test_version_changes_when_pages_change(tmp_path, monkeypatch):
    import vbhub.api as api
    for name in list(api.STATIC) + ["index.html", "post.html"]:
        src = api.WEB / name
        if src.exists():
            (tmp_path / name).write_bytes(src.read_bytes())
    monkeypatch.setattr(api, "WEB", tmp_path)
    before = api.asset_version()
    (tmp_path / "panel.js").write_text((tmp_path / "panel.js").read_text() + "\n// changed\n")
    assert api.asset_version() != before
