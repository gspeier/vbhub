"""Monitoring: phone alerts for failures and recoveries, backup and system checks."""
import asyncio
import json
import time

from vbhub.drivers import VirtualDriver
from vbhub.monitor import Health, Monitor, Notifier
from vbhub.scheduler import Scheduler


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


def make_monitor(path):
    h = Health(fail_threshold=1)
    return Monitor(h, Notifier.__new__(Notifier), None, Scheduler(VirtualDriver(echo=False)), backup_status=path), h


def test_monitor_flags_failed_and_stale_uploads(tmp_path):
    f = tmp_path / "last-upload.json"
    m, h = make_monitor(f)
    m.check_backup()
    assert "backup" not in h.components                                    # nothing yet: no news
    f.write_text(json.dumps({"ok": True, "last_ok_at": time.time()}))
    m.check_backup(); assert h.components["backup"].ok
    f.write_text(json.dumps({"ok": False, "error": "token expired", "last_ok_at": time.time()}))
    m.check_backup(); assert "token expired" in h.components["backup"].last_error
    m2, h2 = make_monitor(f)
    f.write_text(json.dumps({"ok": True, "last_ok_at": time.time() - 3 * 86400}))
    m2.check_backup(); assert "no successful upload in 72 hours" in h2.components["backup"].last_error


def test_monitor_flags_missing_system_settings(tmp_path):
    def check(status):
        p = tmp_path / "last-upload.json"
        p.write_text(json.dumps(status))
        h = Health(fail_threshold=1)
        m = Monitor.__new__(Monitor)
        m.health, m.backup_status, m.backup_max_age = h, p, 2 * 86400
        m.check_backup()
        return h
    now = time.time()
    assert check({"ok": True, "last_ok_at": now}).problems == []                     # older status files: no flag
    assert "backup" in check({"ok": True, "last_ok_at": now, "system_at": None}).problems
    assert "backup" in check({"ok": True, "last_ok_at": now, "system_at": now - 5 * 86400}).problems
    assert check({"ok": True, "last_ok_at": now, "system_at": now - 3600}).problems == []


def test_a_service_outage_is_one_line_and_still_counts(caplog):
    """FireBoard answering 503 is their outage: a one-line warning, not a traceback, and the panel
    still turns red (and the phone gets told) if it keeps happening."""
    import asyncio
    import logging

    import httpx

    from vbhub.monitor import Health
    from vbhub.plugins.base import Plugin, run_watch, temporary

    req = httpx.Request("GET", "https://fireboard.io/api/v1/devices.json")
    down = httpx.HTTPStatusError("503", request=req, response=httpx.Response(503, request=req))
    assert temporary(down) == "fireboard.io answered 503 Service Unavailable"
    assert "fireboard.io" in temporary(httpx.ConnectError("no route", request=req))
    assert temporary(httpx.ConnectError("no route")) == "the service didn't answer (ConnectError)"
    bad = httpx.HTTPStatusError("401", request=req, response=httpx.Response(401, request=req))
    assert temporary(bad) is None and temporary(KeyError("x")) is None          # real problems keep the traceback

    class Flaky(Plugin):
        name = "smoker"

        def __init__(self):
            self.calls = 0

        async def watch(self):
            self.calls += 1
            if self.calls == 3:
                raise asyncio.CancelledError
            raise down

        def next_sleep(self):
            return 0

    health = Health(fail_threshold=2)
    with caplog.at_level(logging.WARNING, logger="vbhub.plugins"):
        try:
            asyncio.run(run_watch(Flaky(), None, health))
        except asyncio.CancelledError:
            pass
    lines = [r for r in caplog.records if r.name == "vbhub.plugins"]
    assert len(lines) == 2 and all(r.levelno == logging.WARNING and r.exc_info is None for r in lines)
    assert "smoker: fireboard.io answered 503" in lines[0].getMessage()
    assert "smoker" in health.problems
