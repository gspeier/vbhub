"""Morning summary: one screen with the day at a glance, and a wake-up moment.

Lines, most important first (lower ones are dropped when the board is full):
  greeting + date · weather now and high/low · today's first events · a game today or
  last night's result · the nearest countdown (trip, Eagles game, #countdown event) ·
  full moon tonight · sunrise and sunset

It borrows data from the other sources that are turned on (weather, calendar, countdown,
trip, nfl, mlb) instead of calling those services itself. Any source that fails is skipped.

Wake-up moment: once a day, when quiet hours end (or at VBHUB_MORNING_AT if quiet hours are
off), the summary goes up with a wave and holds for VBHUB_MORNING_HOLD seconds (default 900).
VBHUB_MORNING_DAYS=mon,tue,wed,thu,fri,sat,sun limits which days that happens.
"""
from __future__ import annotations

import datetime as dt
import logging
import os

from .. import effects
from ..render import cell_len, lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

log = logging.getLogger("vbhub.morning")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def fit(left: str, right: str, width: int = 22) -> str:
    """lr() that shortens the left side instead of losing the right side."""
    room = width - cell_len(right) - 1
    while cell_len(left) > room and left:
        left = left[:-1]
    return lr(left.rstrip(), right, width)


def when(days: int) -> str:
    return "TODAY" if days <= 0 else "TOMORROW" if days == 1 else f"{days} DAYS"


def wake_time(settings) -> dt.time:
    """When quiet hours end (or VBHUB_MORNING_AT if quiet hours are off)."""
    raw = os.environ.get("VBHUB_QUIET_HOURS")
    window = "22:00-07:00" if raw is None else raw
    if window and "-" in window:
        return dt.time.fromisoformat(window.split("-", 1)[1].strip())
    return dt.time.fromisoformat(str(settings.opt("morning_at", "06:30")))


def greeting(hour: int) -> str:
    return "GOOD MORNING" if hour < 12 else "GOOD AFTERNOON" if hour < 17 else "GOOD EVENING"


class MorningPlugin(Plugin):
    name = "morning"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.peers: dict = {}          # set by the app: the other enabled plugins
        self.hold = float(self.settings.opt("morning_hold", 900))
        self.days = [d.strip().lower()[:3] for d in str(self.settings.opt("morning_days", ",".join(DAYS))).split(",")]

    def _now(self) -> dt.datetime:
        return dt.datetime.now(self.settings.zone)

    async def _try(self, label: str, coro):
        try:
            return await coro
        except Exception as e:  # noqa: BLE001
            log.info("morning: skipping %s (%s)", label, e)
            return None

    async def build(self):
        now = self._now()
        today = now.date()
        p = self.peers
        lines: list = [fit(f"{{yellow}} {greeting(now.hour)}", f"{now:%b} {now.day}".upper())]

        if "weather" in p:
            w = await self._try("weather", p["weather"].summary())
            if w:
                lines.append(fit(f"{w['temp']}° {w['cond']}", f"{w['hi']}/{w['lo']}"))

        events, calendar_ok = [], False
        if "calendar" in p:
            got = await self._try("calendar", p["calendar"].day_events(today))
            calendar_ok = got is not None          # None = couldn't read it, [] = nothing today
            events = got or []
        extras: list[str] = []   # sports and countdown lines, in priority order

        for sport in ("nfl", "mlb"):
            if sport in p:
                h = await self._try(sport, p[sport].headline())
                if h and h[0] in ("today", "result", "live"):
                    tile = "{green}" if sport == "nfl" else "{blue}"
                    extras.append(f"{tile} {h[2]}")

        countdowns: list[tuple[int, str]] = []
        if "trip" in p:
            during = []
            for kind, days, text in await self._try("trip", p["trip"].morning_lines(today)) or []:
                if kind == "during":
                    during.append("{blue} " + text)
                else:
                    countdowns.append((days, text))
            extras = during + extras
        if "countdown" in p:
            countdowns += await self._try("countdown", p["countdown"].upcoming(today)) or []
        if "nfl" in p:
            h = await self._try("nfl", p["nfl"].headline())
            if h and h[0] == "next" and h[1] is not None and h[1] <= 7:
                countdowns.append((h[1], h[2], *h[3:4]))         # with the kickoff day and time
        if countdowns:
            days, name, *right = min(countdowns, key=lambda c: c[0])
            extras.append(fit(name.upper(), right[0] if right else when(days)))
        if "occasions" in p:   # birthdays, anniversaries and holidays today lead the highlights
            extras = (await self._try("occasions", p["occasions"].today_lines(today)) or []) + extras
        if "sky" in p:         # full moon and sunrise/sunset: only when there's room left
            extras += await self._try("sky", p["sky"].morning_lines(today)) or []

        # Fill order: events (up to two rows, at least one), then highlights, then a "+N more" note
        # only if there's still room. Highlights (game, countdown) beat extra calendar rows.
        room = 6 - len(lines)
        reserve = min(len(extras), 2)
        n_events = min(len(events), 2, max(1 if events else 0, room - reserve))
        event_lines = [("{green} " + e.name) if e.all_day else f"{_t(e.start)} {e.name}"
                       for e in sorted(events, key=lambda e: (not e.all_day, e.start))[:n_events]]
        if not events and calendar_ok:
            event_lines = ["CALENDAR IS CLEAR"] if room - reserve >= 1 else []
        shown_extras = extras[:max(0, room - len(event_lines))]
        more = []
        if len(events) > n_events and room - len(event_lines) - len(shown_extras) >= 1:
            more = [f"+{len(events) - n_events} MORE TODAY"]
        lines += event_lines + more + shown_extras
        return render_lines(lines, align="left").grid

    # -- the wake-up moment --
    def _wake_time(self) -> dt.time:
        return wake_time(self.settings)

    async def watch(self):
        now = self._now()
        if DAYS[now.weekday()] not in self.days:
            return None
        wake = now.replace(hour=self._wake_time().hour, minute=self._wake_time().minute, second=0, microsecond=0)
        if not (wake <= now < wake + dt.timedelta(hours=2)) or self.kv("woke") == now.date().isoformat():
            return None
        self.kv_set("woke", now.date().isoformat())
        out = await self.build()
        return Message(grid=out, priority=PRIORITIES["normal"], hold_seconds=self.hold, hold_priority=20,
                       transition=effects.transition("wave"), source="plugin:morning", bypass_quiet=True)

    def next_sleep(self) -> float:
        return 60


def _t(t: dt.datetime) -> str:
    h = t.hour % 12 or 12
    return f"{h}{'' if t.minute == 0 else f':{t.minute:02d}'}{'A' if t.hour < 12 else 'P'}"
