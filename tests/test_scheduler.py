import asyncio

from vbhub.drivers import VirtualDriver
from vbhub.render import render_text
from vbhub.scheduler import Message, Scheduler


def g(t):
    return render_text(t).grid


async def _run_for(s, seconds):
    task = asyncio.create_task(s.run())
    await asyncio.sleep(seconds)
    task.cancel()


def test_priority_order_and_rate_limit():
    async def go():
        d = VirtualDriver(echo=False)
        s = Scheduler(d, min_interval=0.05)
        s.submit(Message(grid=g("LOW"), priority=10))
        s.submit(Message(grid=g("HIGH"), priority=90))
        await _run_for(s, 0.3)
        return d.writes
    writes = asyncio.run(go())
    assert writes[0] == g("HIGH") and writes[1] == g("LOW")


def test_hold_blocks_lower_priority_but_not_higher():
    async def go():
        d = VirtualDriver(echo=False)
        s = Scheduler(d, min_interval=0.01)
        task = asyncio.create_task(s.run())
        s.submit(Message(grid=g("MANUAL"), priority=50, hold_seconds=10))
        await asyncio.sleep(0.05)
        s.submit(Message(grid=g("WEATHER"), priority=10))
        await asyncio.sleep(0.05)
        blocked = d.grid == g("MANUAL")
        s.submit(Message(grid=g("URGENT"), priority=100))
        await asyncio.sleep(0.05)
        task.cancel()
        return blocked, d.writes
    blocked, writes = asyncio.run(go())
    # manual held off the weather; urgent cut in; weather (still queued) followed once urgent had no hold
    assert blocked and writes == [g("MANUAL"), g("URGENT"), g("WEATHER")]


def test_same_key_replaces_and_ttl_expires():
    async def go():
        s = Scheduler(VirtualDriver(echo=False), min_interval=100)
        s.last_write_at = 10**12  # pretend we just wrote; nothing can go out
        s.submit(Message(grid=g("OLD"), key="plugin:weather"))
        s.submit(Message(grid=g("NEW"), key="plugin:weather"))
        s.submit(Message(grid=g("STALE"), ttl_seconds=0.01))
        await asyncio.sleep(0.05)
        return [m.grid for m in s.pending()]
    pending = asyncio.run(go())
    assert pending == [g("NEW")]


def test_failed_write_is_retried():
    class Flaky(VirtualDriver):
        def __init__(self):
            super().__init__(echo=False)
            self.fail = 1

        async def write(self, grid, transition=None):
            if self.fail:
                self.fail -= 1
                raise ConnectionError("board offline")
            await super().write(grid, transition)

    async def go():
        d = Flaky()
        s = Scheduler(d, min_interval=0.02)
        s.submit(Message(grid=g("RETRY ME")))
        await _run_for(s, 0.2)
        return d.writes
    assert asyncio.run(go()) == [g("RETRY ME")]


# ------------------------------------------------- saved across restarts ----
def test_waiting_messages_survive_a_restart(tmp_path):
    import time

    from vbhub.store import Store
    db = str(tmp_path / "hub.db")
    s = Scheduler(VirtualDriver(echo=False), Store(db), min_interval=100)
    s.submit(Message(grid=g("DINNER AT 7"), priority=90, source="home-assistant", hold_seconds=600))
    s.submit(Message(grid=g("FACT"), priority=10, source="plugin:facts"))       # the hub rebuilds its own
    s.submit(Message(grid=g("ROTATION"), priority=10, source="api", key="rotation"))
    s.submit(Message(grid=g("OLD"), priority=50, source="cli", ttl_seconds=60,
                     created_at=time.time() - 120))                              # already expired
    s.submit(Message(grid=g("STALE"), priority=50, source="cli", created_at=time.time() - 2 * 86400))

    again = Scheduler(VirtualDriver(echo=False), Store(db), min_interval=100)
    assert again.restore() == 1
    [m] = again.pending()
    assert m.grid == g("DINNER AT 7") and m.hold_seconds == 600 and m.source == "home-assistant"
    assert again.restore() == 0                                                  # no doubles


def test_written_and_cancelled_messages_are_forgotten(tmp_path):
    from vbhub.store import Store
    db = str(tmp_path / "hub.db")

    async def go():
        s = Scheduler(VirtualDriver(echo=False), Store(db), min_interval=0.01)
        s.submit(Message(grid=g("SHOWN"), source="cli"))
        await _run_for(s, 0.05)
        gone = s.submit(Message(grid=g("TAKEN BACK"), source="web"))
        s.cancel(gone.id)
    asyncio.run(go())
    assert Scheduler(VirtualDriver(echo=False), Store(db)).restore() == 0
