"""The rotation: playlists, time blocks, turns that survive restarts, what comes next."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.monitor import Health
from vbhub.plugins.base import Plugin
from vbhub.quiet import QuietHours
from vbhub.render import grid_to_text
from vbhub.rotation import Rotator
from vbhub.scheduler import Scheduler
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


def at(h, m=0, day=1):
    return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)   # Dec 1 2026 is a Tuesday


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


def test_rotation_and_plugin_turns_survive_a_restart(tmp_path):
    db = str(tmp_path / "hub.db")

    class Turns(Plugin):
        name = "turns"
    p = Turns(Settings(), None, Store(db))
    assert [p.next_turn() for _ in range(3)] == [0, 1, 2]
    again = Turns(Settings(), None, Store(db))                  # the hub restarted
    assert again.next_turn() == 3

    class Sched:
        current = None

        def submit(self, m):
            self.last = m

    class Named(Plugin):
        def __init__(self, name):
            self.name, self._turn, self.store = name, None, None

        async def build(self):
            return self.name.upper()

    plugins = {n: Named(n) for n in ("weather", "facts", "quote")}
    store = Store(db)
    r = Rotator(Settings(tz="America/Chicago"), Sched(), plugins, store=store)
    r.config = {"blocks": [], "default": ["weather", "facts", "quote"]}
    assert asyncio.run(r.step()) == "weather"
    r2 = Rotator(Settings(tz="America/Chicago"), Sched(), plugins, store=Store(db))
    r2.config = r.config
    assert asyncio.run(r2.step()) == "facts"                    # picks up after weather, not back at the top


def test_rotation_forecasts_what_comes_next():
    class Named:
        rotation = True

        def __init__(self, name):
            self.name = name

        async def build(self):
            return self.name.upper()

    class Sched:
        current = None

        def submit(self, m):
            pass

    plugins = {n: Named(n) for n in ("weather", "facts", "quote")}
    r = Rotator(Settings(tz="America/Chicago"), Sched(), plugins)
    r.config = {"blocks": [], "default": ["weather", "facts", "quote"]}
    now = dt.datetime(2026, 12, 3, 11, 0, tzinfo=TZ)
    up = r.upcoming(4, now)
    assert [u["name"] for u in up] == ["weather", "facts", "quote", "weather"]
    assert up[1]["at"] - up[0]["at"] == r.dwell
    asyncio.run(r.step())                                           # weather shown
    assert [u["name"] for u in r.upcoming(2)] == ["facts", "quote"]
    r.quiet, r.last_step_at = QuietHours((dt.time(11, 4), dt.time(7)), TZ), None
    assert [u["name"] for u in r.upcoming(5, now)] == ["facts", "quote", "quiet"]     # 11:00, 11:02:30, then quiet
    r.paused = True
    assert r.upcoming(3, now) == []


# ------------------------------------------------------ following the sun ----
def test_sun_times_are_close_to_the_almanac():
    from vbhub.sun import sun_times
    rise, set_ = sun_times(dt.date(2026, 6, 21), 44.9778, -93.2650)      # Minneapolis, longest day
    assert rise.astimezone(TZ).strftime("%H:%M") in ("05:25", "05:26", "05:27")
    assert set_.astimezone(TZ).strftime("%H:%M") in ("21:02", "21:03", "21:04")
    assert sun_times(dt.date(2026, 12, 21), 69.65, 18.96) is None        # polar night in Tromso


def test_blocks_can_follow_sunset(monkeypatch):
    monkeypatch.setenv("VBHUB_WEATHER_LAT", "44.9778")
    monkeypatch.setenv("VBHUB_WEATHER_LON", "-93.2650")
    cfg = {"blocks": [{"name": "dusk", "from": "sunset-30", "to": "22:00", "plugins": ["e"]},
                      {"name": "dawn", "from": "sunrise", "to": "sunrise+60", "plugins": ["w"]}],
           "default": ["d"]}
    r, _ = make_rotator([Fake(n, n) for n in "dew"], cfg)
    # Dec 1 in Minneapolis: sunrise 7:31, sunset 4:33, so dusk starts at 4:03
    assert r.block(at(16, 10))[0] == "dusk" and r.block(at(15, 55))[0] == "default"
    assert r.block(at(7, 40))[0] == "dawn" and r.block(at(8, 40))[0] == "default"


def test_a_bad_block_is_skipped_not_fatal(monkeypatch):
    monkeypatch.delenv("VBHUB_WEATHER_LAT", raising=False)
    cfg = {"blocks": [{"name": "dusk", "from": "sunset", "to": "22:00", "plugins": ["e"]},
                      {"name": "typo", "from": "7am", "to": "9am", "plugins": ["e"]},
                      {"name": "evening", "from": "17:00", "to": "22:00", "plugins": ["e"]}],
           "default": ["d"]}
    r, _ = make_rotator([Fake(n, n) for n in "de"], cfg)
    assert r.block(at(18))[0] == "evening" and r.block(at(12))[0] == "default"


# ------------------------------------------------------ how often it changes ----
def test_changing_how_often_from_the_panel_sticks(tmp_path):
    from fastapi.testclient import TestClient

    from vbhub.api import create_app
    db = str(tmp_path / "hub.db")

    def app():
        return create_app(Settings(driver="virtual", min_interval=15, plugins=[]), driver=VirtualDriver(echo=False),
                          store=Store(db), background=False)

    with TestClient(app()) as c:
        r = c.get("/rotation").json()
        assert r["dwell_seconds"] == r["default_dwell_seconds"] == 150
        assert c.post("/rotation/dwell", json={"minutes": 5}).json()["dwell_seconds"] == 300
        assert c.post("/rotation/dwell", json={"minutes": 0.1}).status_code == 422      # faster than the board allows
        assert c.post("/rotation/dwell", json={"minutes": -1}).status_code == 422
    with TestClient(app()) as c:                                                         # the hub restarted
        assert c.get("/rotation").json()["dwell_seconds"] == 300
        assert c.post("/rotation/dwell", json={"minutes": None}).json()["dwell_seconds"] == 150
    with TestClient(app()) as c:
        assert c.get("/rotation").json()["dwell_seconds"] == 150


def test_the_new_pace_starts_now_and_shapes_the_forecast():
    cfg = {"dwell_seconds": 60, "blocks": [], "default": ["a", "b"]}
    r, _ = make_rotator([Fake("a", "AAA"), Fake("b", "BBB")], cfg)
    r.set_dwell(600)
    assert r._wake.is_set() and r.dwell == 600
    up = r.upcoming(2, at(12))
    assert up[1]["at"] - up[0]["at"] == 600
