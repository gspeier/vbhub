"""Great Lakes surface temperature: NOAA GLERL's daily lake-wide average (satellite, free, no key).

  {blue} LAKE SUPERIOR
  SURFACE 41°F
  NORMAL TODAY 39°
  DOWN 3° IN A WEEK
  WARMEST SINCE 2016           (for this date)

The whole-lake average from GLERL's Great Lakes Surface Environmental Analysis (GLSEA), which is
published year round (the buoys come out of the water for winter). "Normal" is the average for this
date since 1995.

  VBHUB_LAKES=superior         any of superior, michigan, huron, erie, ontario
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import time

from ..render import render_lines
from .base import Plugin

BASE = "https://apps.glerl.noaa.gov/coastwatch/webdata/statistic/csv/all_year_glsea_avg_{}_F.csv"
CODES = {"superior": "s", "michigan": "m", "huron": "h", "erie": "e", "ontario": "o", "st clair": "c"}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def parse_csv(text: str) -> dict[int, dict[int, float]]:
    """{year: {day_of_year: temp_f}}"""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {}
    years = [int(y) if y.strip().isdigit() else None for y in rows[0]]
    out: dict[int, dict[int, float]] = {}
    for row in rows[1:]:
        if not row or not row[0].strip().isdigit():
            continue
        day = int(row[0])
        for y, cell in zip(years[1:], row[1:]):
            if y and cell.strip():
                try:
                    out.setdefault(y, {})[day] = float(cell)
                except ValueError:
                    pass
    return out


def summary(data: dict[int, dict[int, float]], today: dt.date) -> dict | None:
    """The latest reading on or before today, its normal, the week's change and a ranking."""
    year = data.get(today.year) or {}
    days = [d for d in year if d <= today.timetuple().tm_yday]
    if not days:
        return None
    day = max(days)
    temp = year[day]
    others = {y: v[day] for y, v in data.items() if y != today.year and day in v}
    normal = sum(others.values()) / len(others) if others else None
    week = year.get(day - 7)
    since = None
    warmer = sorted((y for y, t in others.items() if t >= temp), reverse=True)
    colder = sorted((y for y, t in others.items() if t <= temp), reverse=True)
    if normal is not None and temp > normal:
        since = ("WARMEST", warmer[0] if warmer else None)
    elif normal is not None and temp < normal:
        since = ("COLDEST", colder[0] if colder else None)
    when = dt.date(today.year, 1, 1) + dt.timedelta(days=day - 1)
    return {"temp": temp, "normal": normal, "week": temp - week if week is not None else None,
            "since": since, "when": when}


def lake_grid(name: str, s: dict):
    lines = ["{blue} LAKE " + name.upper(), f"SURFACE {round(s['temp'])}°F"]
    if s["normal"] is not None:
        lines.append(f"NORMAL TODAY {round(s['normal'])}°")
    if s["week"] is not None and round(s["week"]):
        lines.append(f"{'UP' if s['week'] > 0 else 'DOWN'} {abs(round(s['week']))}° IN A WEEK")
    if s["since"] and len(lines) < 6:
        word, year = s["since"]
        day = f"{MONTHS[s['when'].month - 1]} {s['when'].day}"
        lines.append(f"{word} SINCE {year}" if year else f"RECORD {word[:-3]} FOR {day}")
    return render_lines(lines).grid


class LakePlugin(Plugin):
    name = "lake"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.lakes = [x.strip().lower() for x in str(self.settings.opt("lakes", "superior")).split(",")
                      if x.strip().lower() in CODES]
        self._i = 0
        self._cache: dict[str, tuple[float, dict]] = {}

    async def data(self, lake: str) -> dict:
        hit = self._cache.get(lake)
        if hit and time.time() - hit[0] < 6 * 3600:
            return hit[1]
        r = await self.http.get(BASE.format(CODES[lake]), timeout=30)
        r.raise_for_status()
        parsed = parse_csv(r.text)
        self._cache[lake] = (time.time(), parsed)
        return parsed

    async def build(self):
        if not self.lakes:
            raise ValueError("VBHUB_LAKES: superior, michigan, huron, erie or ontario")
        lake = self.lakes[self._i % len(self.lakes)]
        self._i += 1
        s = summary(await self.data(lake), dt.datetime.now(self.settings.zone).date())
        return lake_grid(lake, s) if s else None
