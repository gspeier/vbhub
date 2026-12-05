"""Self-monitoring: track the board and every plugin, and push an alert to your phone
when something breaks (and again when it recovers).

Notifications go to VBHUB_NOTIFY_NTFY and/or VBHUB_NOTIFY_WEBHOOK (see .env.example).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from dataclasses import dataclass

import httpx

from .config import Settings
from .redact import redact

log = logging.getLogger("vbhub.monitor")


@dataclass
class Component:
    name: str
    ok: bool = True
    failures: int = 0
    last_ok: float | None = None
    last_error: str | None = None
    last_error_at: float | None = None
    alerted: bool = False


class Health:
    """Shared registry; anything can report success/failure for a named component."""

    def __init__(self, fail_threshold: int = 3):
        self.components: dict[str, Component] = {}
        self.fail_threshold = fail_threshold
        self.changes: asyncio.Queue | None = None

    def _get(self, name: str) -> Component:
        return self.components.setdefault(name, Component(name))

    def ok(self, name: str) -> None:
        c = self._get(name)
        c.failures, c.ok, c.last_ok = 0, True, time.time()
        if c.alerted:
            c.alerted = False
            self._emit(("recovered", c))

    def fail(self, name: str, error: str) -> None:
        c = self._get(name)
        c.failures += 1
        c.last_error, c.last_error_at = redact(error)[:300], time.time()
        if c.failures >= self.fail_threshold:
            c.ok = False
            if not c.alerted:
                c.alerted = True
                self._emit(("failing", c))

    def broken(self, name: str, error: str) -> None:
        """Not a passing failure: something that won't work until it's fixed (a bad setting)."""
        c = self._get(name)
        c.failures = max(c.failures, self.fail_threshold - 1)
        self.fail(name, error)

    def _emit(self, item) -> None:
        if self.changes is not None:
            self.changes.put_nowait(item)

    def summary(self) -> dict:
        return {n: {"ok": c.ok, "failures": c.failures, "last_ok": c.last_ok,
                    "last_error": c.last_error, "last_error_at": c.last_error_at}
                for n, c in sorted(self.components.items())}

    @property
    def problems(self) -> list[str]:
        return [n for n, c in self.components.items() if not c.ok]


class Notifier:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self.ntfy = settings.get("notify_ntfy")
        self.webhook = settings.get("notify_webhook")
        self.http = http

    @property
    def enabled(self) -> bool:
        return bool(self.ntfy or self.webhook)

    async def send(self, title: str, message: str, priority: str = "default", tags: str = "") -> None:
        try:
            if self.ntfy:
                headers = {"Title": title, "Priority": priority}
                if tags:
                    headers["Tags"] = tags
                await self.http.post(self.ntfy, content=message.encode(), headers=headers, timeout=10)
            if self.webhook:
                await self.http.post(self.webhook, json={"title": title, "message": message}, timeout=10)
        except Exception as e:  # noqa: BLE001
            log.warning("notification failed: %s", e)


class Monitor:
    def __init__(self, health: Health, notifier: Notifier, driver, scheduler, interval: float = 300,
                 backup_status: Path | None = None, backup_max_age_hours: float = 50):
        self.health, self.notifier, self.driver, self.scheduler = health, notifier, driver, scheduler
        self.interval = interval
        self.backup_status = backup_status
        self.backup_max_age = backup_max_age_hours * 3600
        health.changes = asyncio.Queue()

    def check_backup(self) -> None:
        """Off-Pi backups: flag a failed last upload, or no successful upload in ~2 days."""
        if not self.backup_status or not self.backup_status.exists():
            return   # not configured, or the first nightly run hasn't happened yet
        try:
            st = json.loads(self.backup_status.read_text())
        except (OSError, ValueError) as e:
            self.health.fail("backup", f"can't read backup status: {e}")
            return
        if not st.get("ok"):
            self.health.fail("backup", f"last upload failed: {st.get('error') or 'unknown error'}")
        elif time.time() - float(st.get("last_ok_at") or 0) > self.backup_max_age:
            hours = int((time.time() - float(st.get("last_ok_at") or 0)) / 3600)
            self.health.fail("backup", f"no successful upload in {hours} hours")
        elif "system_at" in st and (st["system_at"] is None or time.time() - float(st["system_at"]) > 3 * 86400):
            self.health.fail("backup", "the Pi's own settings aren't being backed up; run sudo /opt/vbhub/scripts/install.sh once")
        else:
            self.health.ok("backup")

    async def check_once(self) -> None:
        try:
            await asyncio.wait_for(self.driver.read(), timeout=20)
            self.health.ok("board")
        except Exception as e:  # noqa: BLE001
            self.health.fail("board", f"{type(e).__name__}: {e}")
        if self.scheduler.last_error:
            self.health.fail("writes", self.scheduler.last_error)
        elif self.scheduler.last_write_at:
            self.health.ok("writes")
        self.check_backup()

    async def _checks(self) -> None:
        while True:
            await self.check_once()
            await asyncio.sleep(self.interval)

    async def _alerts(self) -> None:
        while True:
            kind, c = await self.health.changes.get()
            if kind == "failing":
                log.error("%s is failing: %s", c.name, c.last_error)
                await self.notifier.send(f"Vestaboard: {c.name} isn't working",
                                         f"{c.failures} failures in a row. Latest: {c.last_error}", "high", "warning")
            else:
                log.info("%s recovered", c.name)
                await self.notifier.send(f"Vestaboard: {c.name} is working again", "Recovered.", "low", "white_check_mark")

    async def run(self) -> None:
        await asyncio.gather(self._checks(), self._alerts())
