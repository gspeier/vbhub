"""The rotation: which everyday content shows, in what order, at what time of day.

Plugins provide content via build(); the rotator asks the next plugin in the current
time block's playlist every `dwell_seconds` and puts the result up at low priority.
Anything more important (live games, alerts, manual messages) cuts in ahead of it.

Configure with rotation.json (VBHUB_ROTATION_FILE); see DEFAULT below for the shape.
A plugin can appear more than once in a playlist to show up more often.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from pathlib import Path

from .render import blank_grid, render_text
from .scheduler import PRIORITIES, Message

log = logging.getLogger("vbhub.rotation")

DEFAULT = {
    "dwell_seconds": 150,
    "blocks": [
        {"name": "weekend morning", "days": ["sat", "sun"], "from": "07:00", "to": "10:00",
         "plugins": ["morning", "occasions", "weather", "nws", "sky", "quote", "nfl", "morning", "calendar", "word",
                     "onthisday", "health", "trip", "facts", "art", "birthdays", "forecast", "news",
                     "dadjoke", "goodnews", "air", "snowfall", "homeassistant"]},
        {"name": "weekend", "days": ["sat", "sun"], "from": "10:00", "to": "22:00",
         "plugins": ["nfl", "occasions", "weather", "nws", "mlb", "smoker", "trivia", "facts", "onthisday", "health",
                     "calendar", "art", "countdown", "quote", "word", "trip", "weather", "trivia", "aurora", "birthdays",
                     "birthdays_next", "forecast", "flights", "news", "skywatch", "metronorth", "teams", "playoffs", "dadjoke",
                     "releases", "tours", "movies", "planes", "lake", "science", "goodnews", "teams",
                     "homeassistant", "quakes"]},
        {"name": "morning", "from": "06:00", "to": "09:00",
         "plugins": ["morning", "occasions", "quote", "calendar", "weather", "nws", "morning", "word", "trip",
                     "countdown", "nfl", "stocks", "sky", "birthdays", "forecast", "news", "air", "snowfall", "gas",
                     "goodnews", "dadjoke", "homeassistant"]},
        {"name": "day", "from": "09:00", "to": "17:00",
         "plugins": ["weather", "nws", "occasions", "news", "facts", "trivia", "onthisday", "stocks", "trip", "art",
                     "quote", "health", "word", "countdown", "mlb", "trivia", "facts", "onthisday", "nfl", "sky",
                     "birthdays", "birthdays_next", "forecast", "flights", "news", "skywatch", "metronorth", "teams", "air", "lake",
                     "snowfall", "quakes", "gas", "releases", "tours", "planes", "goodnews", "science",
                     "playoffs"]},
        {"name": "evening", "from": "17:00", "to": "22:00",
         "plugins": ["nfl", "occasions", "aurora", "mlb", "smoker", "weather", "nws", "trivia", "health", "calendar",
                     "facts", "art", "onthisday", "countdown", "trip", "trivia", "sky", "health", "aurora",
                     "birthdays", "forecast", "flights", "news", "skywatch", "metronorth", "teams", "playoffs", "teams", "air",
                     "quakes", "releases", "movies", "dadjoke", "planes", "homeassistant", "goodnews", "science"]},
    ],
    "default": ["weather", "occasions", "facts", "quote", "onthisday", "countdown", "calendar", "word", "art", "birthdays",
                "birthdays_next", "forecast", "news", "skywatch", "teams", "playoffs", "air", "lake", "quakes", "releases",
                "tours", "movies", "dadjoke", "goodnews", "science"],
}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _in_block(b: dict, local: dt.datetime) -> bool:
    if b.get("days") and DAYS[local.weekday()] not in [d.lower()[:3] for d in b["days"]]:
        return False
    start, end = dt.time.fromisoformat(b["from"]), dt.time.fromisoformat(b["to"])
    t = local.time()
    return start <= t < end if start < end else (t >= start or t < end)


class Rotator:
    def __init__(self, settings, scheduler, plugins: dict, quiet=None, store=None, health=None):
        self.settings, self.scheduler, self.plugins = settings, scheduler, plugins
        self.quiet, self.store, self.health = quiet, store, health
        path = Path(str(settings.opt("rotation_file", "rotation.json")))
        self.config = json.loads(path.read_text()) if path.exists() else DEFAULT
        self.dwell = float(self.config.get("dwell_seconds", 150))
        self.paused = bool(store.kv_get("rotation:paused", False)) if store else False
        self.disabled = set(store.kv_get("plugins:disabled", [])) if store else set()
        # where each time block's playlist is up to; kept in the store so restarts don't start over
        self._pos: dict[str, int] = dict(store.kv_get("rotation:pos", {})) if store else {}
        self._wake = asyncio.Event()
        self.last_shown: str | None = None
        self._follow: tuple[str, object] | None = None    # a screen a plugin asked to show next
        self.last_step_at: float | None = None

    # -- state --
    def _save(self) -> None:
        if self.store:
            self.store.kv_set("rotation:paused", self.paused)
            self.store.kv_set("plugins:disabled", sorted(self.disabled))

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self._save()
        self._wake.set()

    def set_enabled(self, name: str, enabled: bool) -> None:
        (self.disabled.discard if enabled else self.disabled.add)(name)
        self._save()

    def is_enabled(self, name: str) -> bool:
        return name not in self.disabled

    def block(self, now: dt.datetime | None = None) -> tuple[str, list[str]]:
        local = now or dt.datetime.now(self.settings.zone)
        for b in self.config.get("blocks", []):
            if _in_block(b, local):
                return b.get("name", f"{b['from']}-{b['to']}"), b["plugins"]
        return "default", self.config.get("default") or list(self.plugins)

    def playlist(self, now: dt.datetime | None = None) -> tuple[str, list[str]]:
        name, items = self.block(now)
        return name, [p for p in items if p in self.plugins and self.plugins[p].rotation and self.is_enabled(p)]

    # -- building --
    async def _build(self, name: str):
        plugin = self.plugins[name]
        try:
            out = await asyncio.wait_for(plugin.build(), timeout=45)
            if self.health:
                self.health.ok(name)
            return out
        except Exception as e:  # noqa: BLE001
            log.warning("plugin %s failed to build: %s", name, e)
            if self.health:
                self.health.fail(name, f"{type(e).__name__}: {e}")
            return None

    def _board_busy(self) -> bool:
        """Don't queue rotation content while something important is holding the board."""
        cur = self.scheduler.current
        if not cur or not self.scheduler._held(dt.datetime.now().timestamp()):
            return False
        floor = cur.hold_priority if cur.hold_priority is not None else cur.priority
        return floor > PRIORITIES["low"]

    def _take_follow_up(self, name: str) -> None:
        """A plugin can ask for another screen right after its own (art: the painting's caption;
        flights: its next page). Asked again after each one, so a plugin can chain several."""
        follow = getattr(self.plugins[name], "follow_up", None)
        out = follow() if callable(follow) else None
        self._follow = (name, out) if out is not None else None

    async def step(self) -> str | None:
        self.last_step_at = dt.datetime.now(dt.timezone.utc).timestamp()
        block, names = self.playlist()
        if self._follow:
            name, out = self._follow
            self._follow = None
            from .plugins.base import to_message
            msg = to_message(out, name, priority=PRIORITIES["low"], ttl=self.dwell * 1.5)
            msg.key = "rotation"
            self.scheduler.submit(msg)
            self.last_shown = name
            if name in self.plugins:
                self._take_follow_up(name)               # a set of screens (flights' pages) keeps going
            return name
        if not names:
            return None
        pos = self._pos.get(block, 0)
        for i in range(len(names)):
            name = names[(pos + i) % len(names)]
            out = await self._build(name)
            if out is None:
                continue
            self._set_pos(block, pos + i + 1)
            self._take_follow_up(name)
            from .plugins.base import to_message
            msg = to_message(out, name, priority=PRIORITIES["low"], ttl=self.dwell * 1.5)
            msg.key = "rotation"
            self.scheduler.submit(msg)
            self.last_shown = name
            return name
        self._set_pos(block, pos + 1)
        return None

    def _set_pos(self, block: str, pos: int) -> None:
        self._pos[block] = pos
        if self.store:
            self.store.kv_set("rotation:pos", self._pos)

    async def show_now(self, name: str) -> Message | None:
        """Put one plugin's current screen up right away (from the control panel)."""
        if name not in self.plugins or not self.plugins[name].rotation:
            raise KeyError(name)
        out = await self._build(name)
        if out is None:
            return None
        from .plugins.base import to_message
        self._take_follow_up(name)                       # its caption follows once the hold ends
        msg = to_message(out, name, priority=PRIORITIES["normal"], ttl=600)
        msg.hold_seconds, msg.source = 300, f"web:{name}"
        return self.scheduler.submit(msg)

    async def settle(self) -> None:
        """Put up something calm as quiet hours begin."""
        mode = self.quiet.settle if self.quiet else "none"
        grid = None
        if mode == "blank":
            grid = blank_grid()
        elif mode.startswith("text:"):
            grid = render_text(mode[5:]).grid
        elif mode in self.plugins:
            out = await self._build(mode)
            if out is not None:
                from .plugins.base import to_message
                grid = to_message(out, mode).grid
        if grid is not None:
            self.scheduler.submit(Message(grid=grid, priority=PRIORITIES["normal"], bypass_quiet=True,
                                          key="rotation", source="quiet:settle", hold_seconds=0))

    def skip(self) -> None:
        self._wake.set()

    async def run(self) -> None:
        was_quiet = False
        log.info("rotation started (dwell %ss)", self.dwell)
        while True:
            quiet = bool(self.quiet and self.quiet.active())
            if quiet and not was_quiet:
                await self.settle()
            was_quiet = quiet
            if not quiet and not self.paused and not self._board_busy():
                await self.step()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.dwell)
            except asyncio.TimeoutError:
                pass

    def upcoming(self, count: int = 8, now: dt.datetime | None = None) -> list[dict]:
        """The next screens the rotation will try, with roughly when: [{"name", "at"}] (at = unix time).
        A source with nothing to show then is skipped, and messages or holds push everything later,
        so this is a forecast, not a promise. Stops at quiet hours."""
        if self.paused:
            return []
        now = now or dt.datetime.now(self.settings.zone)
        start = now.timestamp()
        if self.last_step_at:
            start = max(start, self.last_step_at + self.dwell)
        out, pos = [], dict(self._pos)
        if self._follow:
            out.append({"name": self._follow[0], "at": start, "follow_up": True})
        while len(out) < count:
            at = start + len(out) * self.dwell
            when = dt.datetime.fromtimestamp(at, self.settings.zone)
            if self.quiet and self.quiet.active(when):
                out.append({"name": "quiet", "at": at})
                break
            block, names = self.playlist(when)
            if not names:
                break
            i = pos.get(block, 0)
            out.append({"name": names[i % len(names)], "at": at})
            pos[block] = i + 1
        return out

    def status(self) -> dict:
        block, names = self.playlist()
        return {"paused": self.paused, "block": block, "playlist": names, "dwell_seconds": self.dwell,
                "last_shown": self.last_shown, "disabled": sorted(self.disabled), "upcoming": self.upcoming()}
