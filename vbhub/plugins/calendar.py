"""Google (or any) calendar via its secret iCal address.

  calendar  - today's events (tomorrow's after VBHUB_CALENDAR_TOMORROW_AFTER, default 18:00)
  countdown - big-number countdown to events tagged #countdown (in the title or description),
              and to milestones tagged #milestone (retirement, graduation): those start up to
              1000 days out, show years/months/days to go, and get a moment with an effect on
              round numbers (1000, every 100, 2 years, 1 year, 50, 30, 10, 1) and on the day itself

The calendar's address (VBHUB_CALENDAR_ICS_URLS) and the hide tag are shared with occasions,
birthdays and trip, so they're declared with the hub's own settings (options.py).
"""
from __future__ import annotations

import datetime as dt
import re
import time
from dataclasses import dataclass

import icalendar
import recurring_ical_events

from ..fmt import clock
from ..options import Opt
from .base import Plugin

_CACHE: dict[tuple, tuple[float, list[str]]] = {}
CACHE_SECONDS = 600


@dataclass
class Event:
    name: str
    text: str          # title + description, for tag matching
    start: dt.datetime
    all_day: bool

    @property
    def day(self) -> dt.date:
        return self.start.date()


def _clean_name(summary: str) -> str:
    return re.sub(r"\s*#\w+", "", summary).strip()


def parse_events(ics_texts: list[str], start: dt.date, end: dt.date, tz, hide_tag: str = "#private") -> list[Event]:
    out: list[Event] = []
    for text in ics_texts:
        cal = icalendar.Calendar.from_ical(text)
        for comp in recurring_ical_events.of(cal).between(start, end):
            summary = str(comp.get("SUMMARY", "") or "")
            desc = str(comp.get("DESCRIPTION", "") or "")
            blob = f"{summary}\n{desc}"
            if hide_tag and hide_tag.lower() in blob.lower():
                continue
            if str(comp.get("CLASS", "")).upper() in ("PRIVATE", "CONFIDENTIAL"):
                continue
            s = comp.decoded("DTSTART")
            if isinstance(s, dt.datetime):
                s = s.replace(tzinfo=tz) if s.tzinfo is None else s.astimezone(tz)
                all_day = False
            else:
                s = dt.datetime.combine(s, dt.time(0), tzinfo=tz)
                all_day = True
            out.append(Event(_clean_name(summary), blob, s, all_day))
    return sorted(out, key=lambda e: (e.start, not e.all_day))


def agenda_lines(events: list[Event], day: dt.date, label: str) -> list | None:
    todays = [e for e in events if e.day == day]
    if not todays:
        return None
    rows: list = [f"{{blue}} {label} {day:%a %b} {day.day}".upper()]
    for e in sorted(todays, key=lambda e: (not e.all_day, e.start)):
        rows.append(("{green} " + e.name if e.all_day else f"{clock(e.start)} {e.name}", "left"))
    if len(rows) > 6:
        extra = len(rows) - 5
        rows = rows[:5] + [(f"+{extra} MORE", "left")]
    return rows


def pick_countdowns(events: list[Event], today: dt.date, tag: str, limit: int) -> list[Event]:
    seen, picks = set(), []
    for e in events:
        if e.day < today or tag.lower() not in e.text.lower() or e.name.lower() in seen:
            continue
        seen.add(e.name.lower())
        picks.append(e)
        if len(picks) >= limit:
            break
    return picks


def _add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    return dt.date(y, m, min(d.day, (nxt - dt.timedelta(days=1)).day))     # Jan 31 + 1 month = Feb 28


def time_to_go(today: dt.date, day: dt.date) -> str:
    """'2 YRS 4 MOS 3 DAYS' between two dates, by calendar months (zero parts left out)."""
    months = (day.year - today.year) * 12 + day.month - today.month
    if _add_months(today, months) > day:
        months -= 1
    rest = (day - _add_months(today, months)).days
    y, m = divmod(months, 12)
    parts = [f"{n} {unit if n == 1 else unit + 'S'}" for n, unit in ((y, "YR"), (m, "MO"), (rest, "DAY")) if n]
    return " ".join(parts)


def milestone_moment(days: int) -> bool:
    """Round numbers worth a moment on the board."""
    return days in (1000, 730, 365, 50, 30, 10, 1, 0) or (0 < days < 1000 and days % 100 == 0)


def pick_milestones(events: list[Event], today: dt.date, tag: str, horizon: int) -> list[Event]:
    seen, picks = set(), []
    for e in events:
        if today <= e.day <= today + dt.timedelta(days=horizon) and tag.lower() in e.text.lower() \
                and e.name.lower() not in seen:
            seen.add(e.name.lower())
            picks.append(e)
    return picks


class _CalendarBase(Plugin):
    async def _texts(self) -> list[str]:
        urls = tuple(self.get("calendar_ics_urls"))
        if not urls:
            raise ValueError("set VBHUB_CALENDAR_ICS_URLS to your calendar's secret iCal address")
        cached = _CACHE.get(urls)
        if cached and time.time() - cached[0] < CACHE_SECONDS:
            return cached[1]
        texts = []
        for u in urls:
            r = await self.http.get(u, timeout=20, follow_redirects=True)
            r.raise_for_status()
            texts.append(r.text)
        _CACHE[urls] = (time.time(), texts)
        return texts

    async def _events(self, start: dt.date, end: dt.date) -> list[Event]:
        return parse_events(await self._texts(), start, end, self.settings.zone,
                            self.get("calendar_hide_tag"))


class CalendarPlugin(_CalendarBase):
    name = "calendar"
    title = "Today's calendar"
    about = "Today's events from the family calendar (tomorrow's in the evening)"
    options = [Opt("calendar_tomorrow_after", 18, "From this hour, show tomorrow instead of today", low=0, high=24)]

    async def day_events(self, day: dt.date) -> list[Event]:
        return [e for e in await self._events(day, day + dt.timedelta(days=1)) if e.day == day]

    async def build(self):
        now = self.now()
        day, label = now.date(), "TODAY"
        if now.hour >= self.get("calendar_tomorrow_after"):
            day, label = day + dt.timedelta(days=1), "TOMORROW"
        return agenda_lines(await self._events(day, day + dt.timedelta(days=1)), day, label)


class CountdownPlugin(_CalendarBase):
    name = "countdown"
    title = "Countdowns"
    about = "Countdowns to #countdown events, and milestones (#milestone, e.g. retirement) from 1000 days out"
    options = [
        Opt("countdown_tag", "#countdown", ""),
        Opt("countdown_max", 3, "Take turns through this many upcoming countdowns", low=1),
        Opt("countdown_color", "orange", "Digit color"),
        Opt("countdown_horizon_days", 400, "Only events this many days away or closer", low=1, advanced=True),
        Opt("milestone_tag", "#milestone", ""),
        Opt("milestone_days", 1000, "Start counting down to a milestone this many days out", low=1),
        Opt("milestone_color", "violet", "Digit color for milestones"),
    ]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.tag = self.get("countdown_tag")
        self.milestone_tag = self.get("milestone_tag")
        self.milestone_days = self.get("milestone_days")
        self.milestone_color = self.get("milestone_color")

    async def _picks(self, today: dt.date, limit: int) -> tuple[list[Event], list[Event]]:
        horizon = max(self.get("countdown_horizon_days"), self.milestone_days)
        events = await self._events(today, today + dt.timedelta(days=horizon + 1))
        milestones = pick_milestones(events, today, self.milestone_tag, self.milestone_days)
        names = {e.name.lower() for e in milestones}
        near = [e for e in events if e.day <= today + dt.timedelta(days=self.get("countdown_horizon_days"))]
        regular = [e for e in pick_countdowns(near, today, self.tag, limit + len(names)) if e.name.lower() not in names]
        return regular[:limit], milestones

    def milestone_grid(self, e: Event, today: dt.date):
        from ..render import countdown_grid
        days = (e.day - today).days
        return countdown_grid(e.name, days, self.milestone_color, footer=time_to_go(today, e.day) if days > 0 else None)

    async def upcoming(self, today: dt.date) -> list[tuple[int, str]]:
        """(days away, name) for the morning summary: countdowns, plus milestones on their round
        numbers or in their last month."""
        regular, milestones = await self._picks(today, 5)
        out = [((e.day - today).days, e.name) for e in regular]
        out += [((e.day - today).days, e.name) for e in milestones
                if milestone_moment((e.day - today).days) or (e.day - today).days <= 30]
        return sorted(out)

    async def build(self):
        from ..render import countdown_grid
        today = self.today()
        regular, milestones = await self._picks(today, self.get("countdown_max"))
        items = [("m", e) for e in milestones] + [("c", e) for e in regular]
        if not items:
            return None
        kind, e = items[self.next_turn() % len(items)]
        if kind == "m":
            return self.milestone_grid(e, today)
        return countdown_grid(e.name, (e.day - today).days, self.get("countdown_color"))

    async def watch(self):
        """Once on each round-number day (and the day itself): the milestone with an effect,
        after the morning summary has had its turn."""
        from .. import effects
        from ..quiet import QuietHours
        from ..scheduler import PRIORITIES, Message
        from .morning import wake_time
        now = self.now()
        today = now.date()
        if QuietHours.from_settings(self.settings).active(now):
            return None
        w = wake_time(self.settings)
        if now < now.replace(hour=w.hour, minute=w.minute, second=0, microsecond=0) \
                + dt.timedelta(seconds=self.get("morning_hold")):
            return None
        _, milestones = await self._picks(today, 0)
        for e in milestones:
            days = (e.day - today).days
            key = f"moment:{e.name}:{today.isoformat()}"
            if not milestone_moment(days) or self.kv(key):
                continue
            self.kv_set(key, True)
            return Message(grid=self.milestone_grid(e, today), priority=PRIORITIES["normal"], hold_seconds=600,
                           hold_priority=20, key=f"milestone:{e.name}",
                           frames=[(effects.checker(self.milestone_color, "white"), effects.transition("diagonal"))],
                           transition=effects.transition("wave"), frame_gap=6)
        return None
