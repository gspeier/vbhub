"""Birthdays this month, and next month: a list screen from #birthday events on the family calendar.

  {violet} DECEMBER BIRTHDAYS {violet}
   4 OWEN PARKER
  19 LENA ORTIZ
   1 NOAH              16      <- the age they turn, when the description has "born 2011"

Today's birthdays get a violet tile in the first column. More than five in a month: the pages show
back to back ("MARCH BIRTHDAYS 1/2", then 2/2 on the next turn). A month with no birthdays is skipped.
#private events never show. Anniversaries and holidays aren't listed; occasions covers those.

Two rotation entries: "birthdays" (this month) and "birthdays_next" (next month).
"""
from __future__ import annotations

import datetime as dt

from ..fmt import MONTH_NAMES as MONTHS
from ..render import render_lines
from .base import Screens
from .calendar import _CalendarBase
from .occasions import kind_of, person, years_since

COLS = 22
PER_PAGE = 5


def month_span(today: dt.date, offset: int) -> tuple[dt.date, dt.date]:
    """First day of the month `offset` months from today's, and the first day of the month after."""
    y, m = divmod(today.month - 1 + offset, 12)
    start = dt.date(today.year + y, m + 1, 1)
    y2, m2 = divmod(m + 1, 12)
    return start, dt.date(start.year + y2, m2 + 1, 1)


def header(month: str, page: int, pages: int) -> str:
    text = f"{month} BIRTHDAYS" + (f" {page}/{pages}" if pages > 1 else "")
    return "{violet} " + text + " {violet}" if len(text) <= COLS - 4 else text


def row(day: int, who: str, age: int | None, today: bool) -> str:
    """One birthday, padded to exactly 22 cells: [tile] [day] [name ...... age]."""
    mark = "{violet}" if today else " "
    tail = f" {age}" if age else ""
    room = COLS - 4 - len(tail)                 # 1 mark + 2 day + 1 space
    return f"{mark}{day:>2} " + who[:room].ljust(room) + tail


class BirthdaysPlugin(_CalendarBase):
    name = "birthdays"
    title = "Birthdays this month"
    about = "Birthdays this month and next (#birthday events on the family calendar)"
    offset = 0                                   # months from now

    async def month_list(self, today: dt.date) -> tuple[str, list[tuple[dt.date, str, int | None]]]:
        start, end = month_span(today, self.offset)
        seen, out = set(), []
        for e in await self._events(start, end):
            if kind_of(e) != "birthday" or not (start <= e.day < end):
                continue
            who = person(e, "birthday") or e.name.upper()
            if (who, e.day) in seen:
                continue
            seen.add((who, e.day))
            out.append((e.day, who, years_since(e)))
        out.sort(key=lambda x: (x[0], x[1]))
        return MONTHS[start.month - 1], out

    async def build(self):
        today = self.today()
        month, people = await self.month_list(today)
        if not people:
            return None
        pages = [people[i:i + PER_PAGE] for i in range(0, len(people), PER_PAGE)]
        out = Screens()
        for n, page in enumerate(pages):
            lines = [header(month, n + 1, len(pages))]
            lines += [(row(d.day, who, age, d == today), "left") for d, who, age in page]
            out.append(render_lines(lines, valign="top").grid)
        return out if len(out) > 1 else out[0]


class NextMonthBirthdaysPlugin(BirthdaysPlugin):
    name = "birthdays_next"
    title = "Birthdays next month"
    offset = 1
