"""Birthdays, anniversaries, holidays and alerts from the family calendar.

Tags (in the event's title or description; tags never show on the board):
  #birthday     On the day: a confetti celebration ("HAPPY BIRTHDAY ALEX!"), in the rotation all day
                and once with an effect after the morning summary. The week before: a countdown.
                Put a year in the description ("born 2008") to show "ALEX TURNS 18".
  #anniversary  Same, with "HAPPY 25TH ANNIVERSARY" when the description has the year ("married 2001").
  #holiday      A themed screen on the day (colors chosen from the name: Christmas, Halloween, ...),
                and a countdown the week before.
  #alert        Shows the event as an urgent message at its start time; #alert30 = 30 minutes before.
                All-day #alert events show when quiet hours end. Alerts get through quiet hours.

Make birthdays and anniversaries all-day events that repeat yearly. Google's built-in Birthdays
calendar can't be read (it has no secret address), so they need to be on the family calendar.

Holidays also come automatically from Google's public US holidays calendar (no tags needed).
Everything in it is included unless it matches VBHUB_HOLIDAYS_EXCLUDE (comma-separated,
case-insensitive, matches part of the name: "Daylight Saving" drops both "starts" and "ends").
If the family calendar has a #holiday event on the same day, that one is used instead.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import time

from .. import effects
from ..fmt import clock, ordinal
from ..options import Opt
from ..quiet import QuietHours
from ..render import countdown_grid, render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .calendar import Event, _CalendarBase, parse_events
from .health import confetti_row

log = logging.getLogger("vbhub.occasions")
KINDS = ("birthday", "anniversary", "holiday")
GOOGLE_US_HOLIDAYS = ("https://calendar.google.com/calendar/ical/"
                      "en.usa%23holiday%40group.v.calendar.google.com/public/basic.ics")
# No "Happy" for these.
SOLEMN = ("memorial day", "good friday", "remembrance", "patriot day", "yom kippur", "ash wednesday")
# "Christmas Day" reads better as "MERRY CHRISTMAS!"
DROP_DAY = ("christmas day", "thanksgiving day", "new year's day", "new years day")
ALERT_TAG = re.compile(r"#alert(\d{0,3})\b", re.I)
YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")

# (keywords, color 1, color 2, greeting word)
THEMES = [
    (("christmas", "xmas"), "red", "green", "MERRY"),
    (("hanukkah", "chanukah"), "blue", "white", "HAPPY"),
    (("new year",), "yellow", "white", "HAPPY"),
    (("halloween",), "orange", "violet", "HAPPY"),
    (("thanksgiving",), "orange", "yellow", "HAPPY"),
    (("valentine",), "red", "white", "HAPPY"),
    (("july 4", "fourth of july", "4th of july", "independence"), "red", "blue", "HAPPY"),
    (("patrick",), "green", "white", "HAPPY"),
    (("easter",), "yellow", "violet", "HAPPY"),
    (("mother", "father"), "violet", "yellow", "HAPPY"),
]


def kind_of(e: Event) -> str | None:
    text = e.text.lower()
    return next((k for k in KINDS if f"#{k}" in text), None)


def years_since(e: Event) -> int | None:
    """From a 4-digit year in the description ('born 2008', 'married 2001')."""
    desc = e.text.split("\n", 1)[1] if "\n" in e.text else ""
    m = YEAR.search(desc)
    if not m:
        return None
    n = e.day.year - int(m.group(1))
    return n if 0 < n < 125 else None


def person(e: Event, kind: str) -> str:
    """'Alex's birthday' -> 'ALEX'; 'Pat & Jordan anniversary' -> 'PAT & JORDAN'."""
    words = {"birthday": r"happy|birthday|bday|b-day", "anniversary": r"happy|wedding|anniversary"}[kind]
    name = re.sub(rf"(?i)\b({words})\b", " ", e.name)
    name = re.sub(r"(?i)'s\b|’s\b", "", name)
    name = re.sub(r"\s+", " ", name).strip(" -:,!")
    return name.upper()[:18]


def theme(name: str) -> tuple[str, str, str]:
    low = name.lower()
    for keys, c1, c2, word in THEMES:
        if any(k in low for k in keys):
            return c1, c2, word
    return "violet", "yellow", "HAPPY"


def holiday_greeting(name: str) -> str:
    low = name.lower().strip()
    n = name.upper().strip()
    if any(k in low for k in SOLEMN):
        return n
    if re.search(r"\b(starts|ends|begins)$", low):        # "Daylight Saving Time starts"
        return n
    if low in DROP_DAY:
        n = re.sub(r" DAY$", "", n)                         # "CHRISTMAS DAY" -> "CHRISTMAS"
        n = re.sub(r"'S$", "", n).strip()                  # "NEW YEAR'S" -> "NEW YEAR"
    if n.startswith(("HAPPY ", "MERRY ")):
        return n + "!"
    return f"{theme(name)[2]} {n}!"


def birthday_grid(e: Event):
    who, age = person(e, "birthday"), years_since(e)
    middle = ["HAPPY BIRTHDAY", f"{who}!" if who else "", f"{who.split()[0] if who else 'YOU'} TURNS {age}!" if age else ""]
    return render_lines([confetti_row(0)] + middle + [""] + [confetti_row(3)]).grid


def anniversary_grid(e: Event):
    who, n = person(e, "anniversary"), years_since(e)
    head = f"HAPPY {ordinal(n)}" if n else "HAPPY"
    return render_lines(["{red}{white}" * 11, head, "ANNIVERSARY", who, "", "{white}{red}" * 11]).grid


def holiday_grid(e: Event):
    c1, c2, _ = theme(e.name)
    return effects.framed(holiday_greeting(e.name), c1, c2)


def short_line(e: Event, kind: str) -> str:
    """One row for the morning summary."""
    if kind == "birthday":
        who = person(e, "birthday")
        line = f"HAPPY BDAY {who}!" if who else "HAPPY BIRTHDAY!"
        return "{violet} " + line[:20]
    if kind == "anniversary":
        return "{red} HAPPY ANNIVERSARY!"
    return "{" + theme(e.name)[0] + "} " + holiday_greeting(e.name)[:20]


def countdown_name(e: Event, kind: str) -> str:
    if kind == "birthday":
        who = person(e, "birthday")
        return f"{who}'S BIRTHDAY" if who else "BIRTHDAY"
    if kind == "anniversary":
        return "ANNIVERSARY"
    return e.name.upper()


class OccasionsPlugin(_CalendarBase):
    name = "occasions"
    title = "Birthdays & holidays"
    about = "Birthdays, anniversaries, holidays and alerts (tags on family-calendar events; see README)"
    options = [
        Opt("occasions_days_before", 7, "Count down to an occasion from this many days before", low=0),
        Opt("alert_hold", 600.0, "How long an #alert stays up (seconds)", low=0),
        Opt("alert_push", False, "Also send #alert events to your phone"),
        Opt("holidays_ics_url", GOOGLE_US_HOLIDAYS, "Holidays come from Google's US holidays calendar; blank "
            "turns that off", blank="", advanced=True),
        Opt("holidays_exclude", [], "Holidays never shown: comma-separated, part of the name, e.g. "
            "Groundhog,Daylight Saving,Tax Day"),
    ]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.days_before = self.get("occasions_days_before")
        self.alert_hold = self.get("alert_hold")
        self.alert_push = self.get("alert_push")
        self.holidays_url = self.get("holidays_ics_url")
        self.exclude = [x.lower() for x in self.get("holidays_exclude")]
        self._holiday_text: tuple[float, str] | None = None

    async def _holiday_feed(self) -> str | None:
        """Google's public holidays calendar, refreshed daily. Failures just mean no automatic holidays."""
        if not self.holidays_url:
            return None
        cached = self._holiday_text
        if cached and time.time() - cached[0] < 86400:
            return cached[1]
        try:
            r = await self.http.get(self.holidays_url, timeout=20, follow_redirects=True)
            r.raise_for_status()
            self._holiday_text = (time.time(), r.text)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't load the holidays calendar: %s", e)
            if cached:
                return cached[1]          # keep using yesterday's copy
            return None
        return self._holiday_text[1]

    def excluded(self, name: str) -> bool:
        low = name.lower()
        return any(x in low for x in self.exclude)

    async def holidays(self, start: dt.date, end: dt.date) -> list[Event]:
        text = await self._holiday_feed()
        if not text:
            return []
        out = []
        for e in parse_events([text], start, end, self.settings.zone, hide_tag=""):
            if not self.excluded(e.name):
                out.append(Event(e.name, f"{e.name}\n#holiday", e.start, e.all_day))
        return out

    async def _upcoming(self, today: dt.date) -> list[tuple[Event, str]]:
        end = today + dt.timedelta(days=self.days_before + 1)
        evs = await self._events(today, end)
        seen, out = set(), []
        for e in evs:
            k = kind_of(e)
            if k and e.day >= today and (e.name, e.day) not in seen:
                seen.add((e.name, e.day))
                out.append((e, k))
        family_holiday_days = {e.day for e, k in out if k == "holiday"}
        for e in await self.holidays(today, end):
            if e.day >= today and e.day not in family_holiday_days and (e.name, e.day) not in seen:
                seen.add((e.name, e.day))
                out.append((e, "holiday"))
        return sorted(out, key=lambda x: x[0].day)

    def _grid(self, e: Event, kind: str):
        return {"birthday": birthday_grid, "anniversary": anniversary_grid, "holiday": holiday_grid}[kind](e)

    # -- for the morning summary --
    async def today_lines(self, today: dt.date) -> list[str]:
        return [short_line(e, k) for e, k in await self._upcoming(today) if e.day == today]

    # -- rotation --
    async def build(self):
        today = self.today()
        items = await self._upcoming(today)
        if not items:
            return None
        todays = [(e, k) for e, k in items if e.day == today]
        if todays:
            e, k = todays[self.next_turn() % len(todays)]
            return self._grid(e, k)
        e, k = items[self.next_turn() % len(items)]
        color = {"birthday": "violet", "anniversary": "red"}.get(k) or theme(e.name)[0]
        return countdown_grid(countdown_name(e, k), (e.day - today).days, color)

    # -- watch: alerts, and one celebration with an effect each occasion day --
    async def watch(self):
        now = self.now()
        today = now.date()
        msg = await self._alerts(now)
        if msg:
            return msg
        if QuietHours.from_settings(self.settings).active(now):
            return None
        from .morning import wake_time
        w = wake_time(self.settings)
        after_morning = now.replace(hour=w.hour, minute=w.minute, second=0, microsecond=0) \
            + dt.timedelta(seconds=self.get("morning_hold"))
        if now < after_morning:
            return None                      # let the morning summary have its moment first
        for e, k in await self._upcoming(today):
            key = f"celebrated:{e.name}:{today.isoformat()}"
            if e.day != today or self.kv(key):
                continue
            self.kv_set(key, True)
            c1, c2 = (("violet", "yellow") if k == "birthday" else ("red", "white") if k == "anniversary"
                      else theme(e.name)[:2])
            return Message(grid=self._grid(e, k), priority=PRIORITIES["normal"], hold_seconds=600,
                           hold_priority=20, frames=[(effects.checker(c1, c2), effects.transition("diagonal"))],
                           transition=effects.transition("wave"), frame_gap=6)
        return None

    async def _alerts(self, now: dt.datetime) -> Message | None:
        from .morning import wake_time
        today = now.date()
        for e in await self._events(today, today + dt.timedelta(days=2)):
            m = ALERT_TAG.search(e.text)
            if not m:
                continue
            if e.all_day:
                if e.day != today:
                    continue
                w = wake_time(self.settings)
                fire_at = now.replace(hour=w.hour, minute=w.minute, second=0, microsecond=0)
            else:
                fire_at = e.start - dt.timedelta(minutes=int(m.group(1) or 0))
            if not (fire_at <= now < fire_at + dt.timedelta(minutes=10)):
                continue                     # not yet, or too late to be useful
            key = f"alerted:{e.name}:{e.start.isoformat()}"
            if self.kv(key):
                continue
            self.kv_set(key, True)
            if e.all_day:
                when = "TODAY"
            else:
                mins = round((e.start - now).total_seconds() / 60)
                when = f"AT {clock(e.start)}" if mins > 60 or mins <= 0 else f"IN {mins} MIN"
            body = render_text(e.name, rows=3).grid
            grid = render_lines(["{red}" * 22], rows=1).grid + body + render_lines([when, "{red}" * 22], rows=2).grid
            if self.alert_push:
                await self.alert(e.name, when.title())
            return Message(grid=grid, priority=PRIORITIES["urgent"], hold_seconds=self.alert_hold,
                           hold_priority=PRIORITIES["urgent"], ttl_seconds=900,
                           transition=effects.transition("curtain"), key=f"alert:{key}")
        return None

    def next_sleep(self) -> float:
        return 60
