"""Google (or any) calendar via its secret iCal address.

  calendar  - today's events (tomorrow's after VBHUB_CALENDAR_TOMORROW_AFTER, default 18:00)
  countdown - big-number countdown to events tagged #countdown (in the title or description),
              and to milestones tagged #milestone (retirement, graduation): those start up to
              1000 days out, show years/months/days to go, and get a moment with an effect on
              round numbers (1000, every 100, 2 years, 1 year, 50, 30, 10, 1) and on the day itself

Config:
  VBHUB_CALENDAR_ICS_URLS   comma-separated secret iCal URLs
  VBHUB_CALENDAR_HIDE_TAG   events containing this are never shown (default #private)
  VBHUB_COUNTDOWN_TAG       default #countdown
  VBHUB_COUNTDOWN_MAX       rotate through this many upcoming countdowns (default 3)
  VBHUB_COUNTDOWN_COLOR     digit color (default orange)
  VBHUB_MILESTONE_TAG       default #milestone
  VBHUB_MILESTONE_DAYS      start counting down this many days out (default 1000)
  VBHUB_MILESTONE_COLOR     digit color (default violet)
"""
from __future__ import annotations

import datetime as dt
import re
import time
from dataclasses import dataclass

import icalendar
import recurring_ical_events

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


def _fmt_time(t: dt.datetime) -> str:
    h = t.hour % 12 or 12
    return f"{h}{'' if t.minute == 0 else f':{t.minute:02d}'}{'A' if t.hour < 12 else 'P'}"


def agenda_lines(events: list[Event], day: dt.date, label: str) -> list | None:
    todays = [e for e in events if e.day == day]
    if not todays:
        return None
    rows: list = [f"{{blue}} {label} {day:%a %b} {day.day}".upper()]
    for e in sorted(todays, key=lambda e: (not e.all_day, e.start)):
        rows.append(("{green} " + e.name if e.all_day else f"{_fmt_time(e.start)} {e.name}", "left"))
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
        urls = tuple(u.strip() for u in str(self.settings.opt("calendar_ics_urls", "")).split(",") if u.strip())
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
                            str(self.settings.opt("calendar_hide_tag", "#private")))


class CalendarPlugin(_CalendarBase):
    name = "calendar"

    async def day_events(self, day: dt.date) -> list[Event]:
        return [e for e in await self._events(day, day + dt.timedelta(days=1)) if e.day == day]

    async def build(self):
        now = dt.datetime.now(self.settings.zone)
        day, label = now.date(), "TODAY"
        if now.hour >= int(self.settings.opt("calendar_tomorrow_after", 18)):
            day, label = day + dt.timedelta(days=1), "TOMORROW"
        return agenda_lines(await self._events(day, day + dt.timedelta(days=1)), day, label)


class CountdownPlugin(_CalendarBase):
    name = "countdown"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._i = 0
        self.tag = str(self.settings.opt("countdown_tag", "#countdown"))
        self.milestone_tag = str(self.settings.opt("milestone_tag", "#milestone"))
        self.milestone_days = int(self.settings.opt("milestone_days", 1000))
        self.milestone_color = str(self.settings.opt("milestone_color", "violet"))

    def _now(self) -> dt.datetime:
        return dt.datetime.now(self.settings.zone)

    def _today(self) -> dt.date:
        return self._now().date()

    async def _picks(self, today: dt.date, limit: int) -> tuple[list[Event], list[Event]]:
        horizon = max(int(self.settings.opt("countdown_horizon_days", 400)), self.milestone_days)
        events = await self._events(today, today + dt.timedelta(days=horizon + 1))
        milestones = pick_milestones(events, today, self.milestone_tag, self.milestone_days)
        names = {e.name.lower() for e in milestones}
        near = [e for e in events if e.day <= today + dt.timedelta(days=int(self.settings.opt("countdown_horizon_days", 400)))]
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
        today = self._today()
        regular, milestones = await self._picks(today, int(self.settings.opt("countdown_max", 3)))
        items = [("m", e) for e in milestones] + [("c", e) for e in regular]
        if not items:
            return None
        kind, e = items[self._i % len(items)]
        self._i += 1
        if kind == "m":
            return self.milestone_grid(e, today)
        return countdown_grid(e.name, (e.day - today).days, str(self.settings.opt("countdown_color", "orange")))

    async def watch(self):
        """Once on each round-number day (and the day itself): the milestone with an effect,
        after the morning summary has had its turn."""
        from .. import effects
        from ..quiet import QuietHours
        from ..scheduler import PRIORITIES, Message
        from .morning import wake_time
        now = self._now()
        today = now.date()
        if QuietHours.from_settings(self.settings).active(now):
            return None
        w = wake_time(self.settings)
        if now < now.replace(hour=w.hour, minute=w.minute, second=0, microsecond=0) \
                + dt.timedelta(seconds=float(self.settings.opt("morning_hold", 900))):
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
