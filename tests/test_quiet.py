"""Quiet hours: the window, overrides, and what gets through."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.monitor import Health
from vbhub.quiet import QuietHours
from vbhub.render import grid_to_text, render_text
from vbhub.rotation import Rotator
from vbhub.scheduler import Message, Scheduler
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


def at(h, m=0, day=1):
    return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)   # Dec 1 2026 is a Tuesday


def make_rotator(plugins, config=None, quiet=None):
    s = Scheduler(VirtualDriver(echo=False), min_interval=100)
    r = Rotator(Settings(tz="America/Chicago"), s, {p.name: p for p in plugins}, quiet, Store(":memory:"), Health(2))
    if config:
        r.config = config
    return r, s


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


def test_settle_screen_bypasses_quiet():
    q = QuietHours((dt.time(0), dt.time(23, 59)), TZ, settle="text:GOOD NIGHT")
    r, s = make_rotator([], {"blocks": [], "default": []}, quiet=q)
    asyncio.run(r.settle())
    [m] = s.pending()
    assert grid_to_text(m.grid) == "GOOD NIGHT" and q.allows(m)


def test_overnight_only_the_newest_from_each_sender_waits():
    s = Scheduler(VirtualDriver(echo=False), min_interval=100)
    s.quiet = QuietHours((dt.time(0), dt.time(23, 59)), TZ, allow=("cli",))
    for text in ("GARAGE OPEN", "GARAGE CLOSED"):
        s.submit(Message(grid=render_text(text).grid, source="home-assistant"))
    s.submit(Message(grid=render_text("HI").grid, source="family:alex"))
    s.submit(Message(grid=render_text("AWAKE").grid, source="cli"))      # allowed: goes up, not trimmed
    s.submit(Message(grid=render_text("ALSO").grid, source="cli"))
    texts = sorted(grid_to_text(m.grid) for m in s.pending())
    assert texts == ["ALSO", "AWAKE", "GARAGE CLOSED", "HI"]
