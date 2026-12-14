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
  - Screens(a, b, ...)         -> several screens that belong together (pages, a question and its
                                  answer): the rotation shows them back to back, one per turn

What a plugin declares:
  name, title           its id (as in VBHUB_PLUGINS) and what the control panel calls it
  options               its settings, as Opt(...) (see options.py); read them with self.get(name)
  uses                  other plugins it borrows from (the morning summary, weather's trip places);
                        the app hands those to it as self.peers
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time

import httpx

from ..config import Settings
from ..options import Opt, SettingError
from ..render import Grid, render_lines, render_text, validate_grid
from ..scheduler import PRIORITIES, Message, Scheduler, parse_priority

log = logging.getLogger("vbhub.plugins")
CACHE_LIMIT = 200                       # remembered API answers per plugin


class Screens(list):
    """Screens that belong together. The rotation shows the first now and the rest on the turns
    right after it, so page 2 follows page 1 and an answer follows its question."""

    def __init__(self, *screens):
        super().__init__(s for s in screens if s is not None)


class Plugin:
    name = "base"
    title = ""                          # what the control panel calls it
    about = ""                          # one line for .env.example
    options: list[Opt] = []
    uses: tuple[str, ...] = ()          # other plugins this one borrows from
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
        self.peers: dict = {}           # set by the app: the plugins named in `uses` that are on
        n = self.name
        try:
            self.interval = float(Settings.raw(f"{n}_interval") or self.default_interval)
            self.event_priority = parse_priority(Settings.raw(f"{n}_event_priority") or self.default_event_priority)
            self.event_hold = float(Settings.raw(f"{n}_hold") or self.default_event_hold)
        except ValueError:
            raise SettingError(f"VBHUB_{n.upper()}_INTERVAL, _EVENT_PRIORITY and _HOLD must be numbers") from None
        self._http_cache: dict = {}

    def get(self, name: str):
        """One of the hub's settings, already converted (see `options`)."""
        return self.settings.get(name)

    def now(self) -> dt.datetime:
        """The time, in the hub's time zone. Tests replace this to set the clock."""
        return dt.datetime.now(self.settings.zone)

    def today(self) -> dt.date:
        return self.now().date()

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
        now = time.time()
        hit = self._http_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        r = await self.http.get(url, params=params, headers=headers, timeout=20)
        r.raise_for_status()
        data = r.json()
        if len(self._http_cache) >= CACHE_LIMIT:              # forget the oldest answers
            for k in sorted(self._http_cache, key=lambda k: self._http_cache[k][0])[:CACHE_LIMIT // 4]:
                del self._http_cache[k]
        self._http_cache[key] = (now, data)
        return data

    def next_turn(self) -> int:
        """0, 1, 2, ... one more each call: which of its screens a plugin shows this turn (take it
        modulo the number of screens). Kept in the store, so a restart or an update carries on
        where the board left off instead of starting every plugin over."""
        if self._turn is None:
            try:
                self._turn = int(self.kv("turn", 0) or 0)
            except (TypeError, ValueError):
                self._turn = 0
        turn = self._turn
        self._turn = turn + 1
        self.kv_set("turn", self._turn)
        return turn

    def kv(self, key, default=None):
        return self.store.kv_get(f"{self.name}:{key}", default) if self.store else default

    def kv_set(self, key, value) -> None:
        if self.store:
            self.store.kv_set(f"{self.name}:{key}", value)

    async def alert(self, title: str, message: str, priority: str = "high") -> None:
        if self.notifier and self.notifier.enabled:
            await self.notifier.send(title, message, priority)


def to_grid(out) -> tuple[Grid, list[str]]:
    if isinstance(out, Screens):
        return to_grid(out[0]) if out else ([], [])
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


def temporary(e: Exception) -> str | None:
    """A short reason if `e` is a service being down or the network dropping, not a bug; else None."""
    if isinstance(e, httpx.HTTPStatusError) and (e.response.status_code >= 500 or e.response.status_code == 429):
        return f"{e.request.url.host} answered {e.response.status_code} {e.response.reason_phrase}".rstrip()
    if isinstance(e, (httpx.TransportError, asyncio.TimeoutError)):
        try:
            host = e.request.url.host          # httpx raises RuntimeError when there's no request
        except (AttributeError, RuntimeError):
            host = "the service"
        return f"{host} didn't answer ({type(e).__name__})"
    return None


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
            if temporary(e):      # their outage or a network blip: one line; it tries again next poll
                log.warning("plugin %s: %s; trying again in %ss", plugin.name, temporary(e), round(plugin.next_sleep()))
            else:
                log.exception("plugin %s watch failed", plugin.name)
            if health:
                health.fail(plugin.name, f"{type(e).__name__}: {e}")
        await asyncio.sleep(plugin.next_sleep())
