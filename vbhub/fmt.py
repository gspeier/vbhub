"""Shared ways of writing dates, times and text for the board, so every screen says them alike."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from . import __version__

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MONTH_NAMES = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER",
               "OCTOBER", "NOVEMBER", "DECEMBER"]
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_KEYS = [d.lower() for d in DAYS]           # mon..sun, as written in settings and rotation.json

# Every request the hub makes says who it is. Some services refuse anything vaguer (Wikimedia wants
# a full https:// contact address; the National Weather Service asks for one).
USER_AGENT = f"vbhub/{__version__} (personal Vestaboard hub; https://github.com/gspeier/vbhub)"

BOARD_PUNCT = set(" !@#$()-+&=;:'\"%,./?")


def month_day(d: dt.date | dt.datetime) -> str:
    """DEC 19"""
    return f"{MONTHS[d.month - 1]} {d.day}"


def weekday_month_day(d: dt.date | dt.datetime) -> str:
    """SAT DEC 19"""
    return f"{DAYS[d.weekday()]} {month_day(d)}"


def clock(t: dt.datetime | dt.time, minutes: bool = False) -> str:
    """7P, 7:30P, 12P: short, for tight rows. With minutes=True always 7:00P (lined-up columns)."""
    h = t.hour % 12 or 12
    mm = f":{t.minute:02d}" if minutes or t.minute else ""
    return f"{h}{mm}{'A' if t.hour < 12 else 'P'}"


def clock_long(t: dt.datetime | dt.time) -> str:
    """7:00 PM: when there's room."""
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def ordinal(n: int) -> str:
    suffix = "TH" if 10 <= n % 100 <= 20 else {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")
    return f"{n}{suffix}"


def parse_time(s: str) -> dt.datetime:
    """An ISO 8601 time from an API ('2026-12-07T18:00Z', '...+00:00'), timezone-aware."""
    s = s.strip().replace("Z", "+00:00")
    for f in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z"):
        try:
            return dt.datetime.strptime(s, f)
        except ValueError:
            pass
    return dt.datetime.fromisoformat(s)


def board_text(s: str) -> str:
    """Accents folded to plain letters, anything the board can't show dropped."""
    s = unicodedata.normalize("NFKD", s.replace(chr(0x2013), "-").replace(chr(0x2014), "-"))   # en and em dashes
    s = "".join(c for c in s if c.isascii() and (c.isalnum() or c in BOARD_PUNCT))
    return re.sub(r"\s+", " ", s).strip()
