"""Quiet hours, rotation, monitoring, backups, and the control endpoints."""
import asyncio
import datetime as dt
import tarfile
import time
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from vbhub.api import create_app
from vbhub.backup import backup
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.monitor import Health, Monitor, Notifier
from vbhub.plugins.base import Plugin
from vbhub.quiet import QuietHours
from vbhub.render import grid_to_text, render_text
from vbhub.rotation import Rotator
from vbhub.scheduler import Message, Scheduler
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


def at(h, m=0, day=1):
    return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)   # Dec 1 2026 is a Tuesday


# ---------------------------------------------------------------- quiet ----
def test_quiet_window_and_rules():
    q = QuietHours((dt.time(22), dt.time(7)), TZ, allow=("cli", "plugin:nfl"))
    assert q.active(at(23)) and q.active(at(3)) and not q.active(at(12)) and not q.active(at(7))
    assert not q.allows(Message(grid=[], source="plugin:weather", priority=10))
    assert q.allows(Message(grid=[], source="plugin:nfl", priority=70))
    assert q.allows(Message(grid=[], source="cli", priority=90))
    assert q.allows(Message(grid=[], source="home-assistant", priority=100))
    assert q.allows(Message(grid=[], source="quiet:settle", bypass_quiet=True))
    assert QuietHours(None, TZ).active(at(3)) is False


def test_quiet_overrides():
    q = QuietHours((dt.time(22), dt.time(7)), TZ)
    q.set_override(True)
    assert q.active() is True
    q.set_override(False)
    assert q.active() is False
    q.set_override(None)
    assert q.override is None


def test_scheduler_holds_disallowed_messages_during_quiet():
    async def go():
        d = VirtualDriver(echo=False)
        s = Scheduler(d, min_interval=0.01)
        s.quiet = QuietHours((dt.time(0), dt.time(23, 59)), TZ, allow=("cli",))
        task = asyncio.create_task(s.run())
        s.submit(Message(grid=render_text("FACT").grid, priority=10, source="plugin:facts"))
        s.submit(Message(grid=render_text("HI MOM").grid, priority=90, source="cli"))
        await asyncio.sleep(0.1)
        task.cancel()
        return d.writes, s.pending()
    writes, pending = asyncio.run(go())
    assert [grid_to_text(w) for w in writes] == ["HI MOM"] and len(pending) == 1


# ------------------------------------------------------------- rotation ----
class Fake(Plugin):
    def __init__(self, name, out, fail=False):
        self.name = name
        super().__init__(Settings(), None, None)
        self.out, self.fail, self.calls = out, fail, 0

    async def build(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("api down")
        return self.out


def make_rotator(plugins, config=None, quiet=None):
    s = Scheduler(VirtualDriver(echo=False), min_interval=100)
    r = Rotator(Settings(tz="America/Chicago"), s, {p.name: p for p in plugins}, quiet, Store(":memory:"), Health(2))
    if config:
        r.config = config
    return r, s


def test_rotation_follows_playlist_and_skips_empty():
    cfg = {"dwell_seconds": 60, "blocks": [], "default": ["a", "b", "c"]}
    r, s = make_rotator([Fake("a", "AAA"), Fake("b", None), Fake("c", "CCC")], cfg)
    shown = [asyncio.run(r.step()) for _ in range(4)]
    assert shown == ["a", "c", "a", "c"]
    assert grid_to_text(s.pending()[0].grid) == "CCC"   # same key: only the latest is queued


def test_rotation_blocks_by_time_and_day():
    cfg = {"blocks": [{"name": "weekend", "days": ["sat", "sun"], "from": "08:00", "to": "22:00", "plugins": ["w"]},
                      {"name": "evening", "from": "17:00", "to": "22:00", "plugins": ["e"]},
                      {"name": "night", "from": "22:00", "to": "06:00", "plugins": ["n"]}],
           "default": ["d"]}
    r, _ = make_rotator([Fake(n, n) for n in "wend"], cfg)
    assert r.block(at(18))[0] == "evening"
    assert r.block(at(18, day=5))[0] == "weekend"     # Saturday
    assert r.block(at(23))[0] == "night" and r.block(at(3))[0] == "night"
    assert r.block(at(12))[0] == "default"


def test_disable_and_failure_tracking():
    cfg = {"blocks": [], "default": ["a", "b"]}
    bad = Fake("b", "x", fail=True)
    r, _ = make_rotator([Fake("a", "AAA"), bad], cfg)
    r.set_enabled("a", False)
    for _ in range(2):
        asyncio.run(r.step())
    assert "b" in r.health.problems and bad.calls == 2
    assert r.playlist()[1] == ["b"]


def test_settle_screen_bypasses_quiet():
    q = QuietHours((dt.time(0), dt.time(23, 59)), TZ, settle="text:GOOD NIGHT")
    r, s = make_rotator([], {"blocks": [], "default": []}, quiet=q)
    asyncio.run(r.settle())
    [m] = s.pending()
    assert grid_to_text(m.grid) == "GOOD NIGHT" and q.allows(m)


# ------------------------------------------------------------- monitor ----
class RecordingNotifier(Notifier):
    def __init__(self):
        self.ntfy, self.webhook, self.sent = "x", None, []

    async def send(self, title, message, priority="default", tags=""):
        self.sent.append(title)


def test_monitor_alerts_once_and_on_recovery():
    class Broken(VirtualDriver):
        broken = True

        async def read(self):
            if self.broken:
                raise ConnectionError("no route to board")
            return self.grid

    async def go():
        h, n, d = Health(fail_threshold=2), RecordingNotifier(), Broken(echo=False)
        m = Monitor(h, n, d, Scheduler(d), interval=0.01)
        task = asyncio.create_task(m._alerts())
        for _ in range(3):
            await m.check_once()
        d.broken = False
        await m.check_once()
        await asyncio.sleep(0.05)
        task.cancel()
        return n.sent
    sent = asyncio.run(go())
    assert sent == ["Vestaboard: board isn't working", "Vestaboard: board is working again"]


# -------------------------------------------------------------- backup ----
def test_backup_contents_and_pruning(tmp_path):
    (tmp_path / ".env").write_text("VBHUB_TOKEN=x")
    (tmp_path / "family.json").write_text("{}")
    st = Store(str(tmp_path / "vbhub.db"))
    st.kv_set("k", 1)
    dest = tmp_path / "backups"
    for i in range(3):
        out = backup(tmp_path, dest, "vbhub.db", keep=30)
    assert len(list(dest.glob("*.tar.gz"))) == 3                       # same second: unique names, nothing lost
    names = tarfile.open(out).getnames()
    assert {".env", "family.json", "vbhub.db"} <= set(names)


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
