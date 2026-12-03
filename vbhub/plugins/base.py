"""Plugin contract.

Three ways a plugin can put things on the board:

  build()               rotation content. Called by the rotator when it's this plugin's turn.
                        Return what to show, or None to be skipped this time.
  watch()               things that can't wait (live scores, alerts). Called every next_sleep()
                        seconds; return a Message (with its own priority/hold/effects) or None.
  handle_event(payload) push data from outside (POST /events/<name>), e.g. an iPhone Shortcut.

Content may be:
  - str                        -> word-wrapped and centered
  - list[str | (str, align)]   -> one row per item
  - a 6x22 grid of character codes
  - a Message                  -> full control: priority, hold, transition, effect frames
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from ..config import Settings
from ..render import Grid, render_lines, render_text, validate_grid
from ..scheduler import PRIORITIES, Message, Scheduler, parse_priority

log = logging.getLogger("vbhub.plugins")


class Plugin:
    name = "base"
    rotation = True                     # provides build() content for the rotation
    push_only = False
    default_interval = 900              # how often watch() runs, if the plugin has one
    default_event_priority = PRIORITIES["normal"]
    default_event_hold = 3600
    _turn: int | None = None

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None, store=None):
        self.settings = settings
        self.http = http
        self.store = store
        self.notifier = None            # set by the app; plugins may push phone alerts
        n = self.name
        self.interval = float(settings.opt(f"{n}_interval", self.default_interval))
        self.event_priority = parse_priority(settings.opt(f"{n}_event_priority", self.default_event_priority))
        self.event_hold = float(settings.opt(f"{n}_hold", self.default_event_hold))
        self._http_cache: dict = {}

    # -- override these --
    async def build(self):
        return None

    async def watch(self):
        raise NotImplementedError

    async def handle_event(self, payload: dict):
        raise NotImplementedError

    def next_sleep(self) -> float:
        return self.interval

    # -- helpers --
    @property
    def has_watch(self) -> bool:
        return type(self).watch is not Plugin.watch

    @property
    def accepts_events(self) -> bool:
        return type(self).handle_event is not Plugin.handle_event

    async def fetch_json(self, url: str, params: dict | None = None, ttl: float = 0,
                         headers: dict | None = None):
        key = (url, tuple(sorted((params or {}).items())))
        hit = self._http_cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        r = await self.http.get(url, params=params, headers=headers, timeout=20)
        r.raise_for_status()
        data = r.json()
        self._http_cache[key] = (time.time(), data)
        return data

    @property
    def _i(self) -> int:
        """Which of its screens this plugin shows next. Kept in the store, so a restart or an
        update picks up where the board left off instead of starting every plugin over."""
        if self._turn is None:
            try:
                self._turn = int(self.kv("turn", 0) or 0)
            except (TypeError, ValueError):
                self._turn = 0
        return self._turn

    @_i.setter
    def _i(self, value: int) -> None:
        if self._turn is None and value == 0:
            return                      # a plugin's own "self._i = 0" at startup: keep the stored turn
        self._turn = int(value)
        self.kv_set("turn", self._turn)

    def kv(self, key, default=None):
        return self.store.kv_get(f"{self.name}:{key}", default) if self.store else default

    def kv_set(self, key, value) -> None:
        if self.store:
            self.store.kv_set(f"{self.name}:{key}", value)

    async def alert(self, title: str, message: str, priority: str = "high") -> None:
        if self.notifier and self.notifier.enabled:
            await self.notifier.send(title, message, priority)


def to_grid(out) -> tuple[Grid, list[str]]:
    if isinstance(out, Message):
        return out.grid, []
    if isinstance(out, str):
        r = render_text(out)
        return r.grid, r.warnings
    if isinstance(out, list) and out and isinstance(out[0], list) and all(isinstance(v, int) for v in out[0]):
        return validate_grid(out), []
    r = render_lines(out)
    return r.grid, r.warnings


def to_message(out, name: str, priority: int = PRIORITIES["low"], ttl: float | None = None) -> Message:
    if isinstance(out, Message):
        msg = out
    else:
        grid, _ = to_grid(out)
        msg = Message(grid=grid, priority=priority)
    if msg.source == "api":
        msg.source = f"plugin:{name}"
    if msg.ttl_seconds is None:
        msg.ttl_seconds = ttl
    return msg


async def run_watch(plugin: Plugin, scheduler: Scheduler, health=None) -> None:
    log.info("plugin %s watching (every %ss to start)", plugin.name, plugin.next_sleep())
    while True:
        try:
            out = await plugin.watch()
            if out is not None:
                msg = to_message(out, plugin.name, priority=PRIORITIES["normal"],
                                 ttl=max(plugin.next_sleep(), 60))
                msg.key = msg.key or f"plugin:{plugin.name}"
                scheduler.submit(msg)
            if health:
                health.ok(plugin.name)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("plugin %s watch failed", plugin.name)
            if health:
                health.fail(plugin.name, f"{type(e).__name__}: {e}")
        await asyncio.sleep(plugin.next_sleep())
