"""On this day: a moment from history, and famous people born today. From Wikipedia's free
"On this day" feed (no key). Two screens take turns in the rotation:

  ON THIS DAY   DEC 2          BORN TODAY     DEC 2
  IN 1804, NAPOLEON IS         BRITNEY SPEARS  1981
  CROWNED EMPEROR OF THE       LUCY LIU        1968
  FRENCH IN NOTRE DAME.        ...

History comes from Wikipedia's editor-picked list for the date, one event per turn, skipping
grim ones (wars, disasters, deaths) by default. Births are ranked by how many people read each
person's Wikipedia page last month, so you see names you know. Fetched once a day.

Config:
  VBHUB_ONTHISDAY_SKIP    comma-separated words; events mentioning any are skipped. Whole words,
                          or a stem ending in * (bomb* matches bombing). Blank = skip nothing.
                          Default: killed,massacre*,murder*,bomb*,terror*,dies,died,death*,executed,
                          genocide*,shooting*,assassinat*,crash*,war,wars,attack*,disaster*
  VBHUB_ONTHISDAY_BIRTHS  how many birthdays to list (1-5, default 5)
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import unicodedata
from urllib.parse import quote

from ..render import RenderError, lr, render_lines, render_text
from .base import Plugin

log = logging.getLogger("vbhub.onthisday")
FEED = "https://en.wikipedia.org/api/rest_v1/feed/onthisday/all/{m:02d}/{d:02d}"
VIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
         "{title}/monthly/{start}/{end}")
# Wikimedia refuses requests that don't identify themselves with a full https:// contact (403).
HEADERS = {"User-Agent": "vbhub/0.5 (home Vestaboard hub; https://github.com/gspeier/vbhub)"}
DEFAULT_SKIP = ("killed,massacre*,murder*,bomb*,terror*,dies,died,death*,executed,genocide*,shooting*,"
                "assassinat*,crash*,war,wars,attack*,disaster*")
BOARD_PUNCT = set(" !@#$()-+&=;:'\"%,./?")
NAME_ROOM = 17            # 22 columns, minus a space and a four-digit year


def board_text(s: str) -> str:
    """Accents folded to plain letters, anything the board can't show dropped."""
    s = unicodedata.normalize("NFKD", s.replace(chr(0x2013), "-").replace(chr(0x2014), "-"))   # en and em dashes
    s = "".join(c for c in s if c.isascii() and (c.isalnum() or c in BOARD_PUNCT))
    return re.sub(r"\s+", " ", s).strip()


def person_name(entry: dict) -> str:
    """'Britney Spears' from the person's page (or the text before the first comma)."""
    pages = entry.get("pages") or []
    name = ((pages[0].get("titles") or {}).get("normalized") or pages[0].get("title", "")) if pages else ""
    name = name or str(entry.get("text", "")).split(",")[0]
    return board_text(re.sub(r"\s*\(.*?\)", "", name.replace("_", " ")))


def history_grid(entry: dict, date_label: str, color: str = "blue"):
    head = render_lines([lr(f"{{{color}}} ON THIS DAY", date_label)], rows=1).grid
    body = render_text(f"IN {entry['year']}, {board_text(entry['text'])}", rows=5, strict=True).grid
    return head + body


def births_grid(people: list[tuple[str, int]], date_label: str, color: str = "yellow"):
    rows = [lr(f"{{{color}}} BORN TODAY", date_label)] + [lr(n, str(y)) for n, y in people[:5]]
    return render_lines(rows, align="left", valign="top").grid


def fits(entry: dict, date_label: str) -> bool:
    try:
        history_grid(entry, date_label)
        return True
    except (RenderError, KeyError, TypeError):
        return False


class OnThisDayPlugin(Plugin):
    name = "onthisday"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._i = 0
        raw = self.settings.opt("onthisday_skip")
        raw = DEFAULT_SKIP if raw is None else raw
        words = [w.strip().lower() for w in str(raw).split(",") if w.strip()]
        # whole words, so "war" doesn't skip Edward or an award; "bomb*" is a stem
        self.skip = [re.compile(r"\b" + re.escape(w[:-1]) if w.endswith("*") else r"\b" + re.escape(w) + r"\b")
                     for w in words]
        self.how_many = max(1, min(5, int(self.settings.opt("onthisday_births", 5))))

    def _today(self) -> dt.date:
        return dt.datetime.now(self.settings.zone).date()

    async def _feed(self, day: dt.date) -> dict:
        return await self.fetch_json(FEED.format(m=day.month, d=day.day), ttl=6 * 3600, headers=HEADERS)

    async def _views(self, title: str, day: dt.date) -> int:
        """Last full month's page views for one article (0 if unknown)."""
        end = day.replace(day=1) - dt.timedelta(days=1)
        url = VIEWS.format(title=quote(title, safe=""), start=end.replace(day=1).strftime("%Y%m%d"),
                           end=end.strftime("%Y%m%d"))
        try:
            data = await self.fetch_json(url, ttl=24 * 3600, headers=HEADERS)
            return sum(int(i.get("views", 0)) for i in data.get("items", []))
        except Exception:  # noqa: BLE001  one missing article shouldn't sink the list
            return 0

    def events(self, feed: dict, date_label: str) -> list[dict]:
        pool = feed.get("selected") or feed.get("events") or []
        ok = [e for e in pool if not any(w.search(str(e.get("text", "")).lower()) for w in self.skip)]
        return [e for e in ok if fits(e, date_label)]

    async def famous_births(self, feed: dict, day: dt.date) -> list[tuple[str, int]]:
        key = f"onthisday:births:{day.isoformat()}"
        cached = self.kv(key)
        if cached:
            return [tuple(x) for x in cached]
        people = []
        for b in feed.get("births") or []:
            name, pages = person_name(b), b.get("pages") or []
            if name and len(name) <= NAME_ROOM and pages and isinstance(b.get("year"), int):
                canonical = (pages[0].get("titles") or {}).get("canonical") or pages[0].get("title", "")
                people.append((name, b["year"], canonical))
        people = people[:150]
        gate = asyncio.Semaphore(8)

        async def views(title):
            async with gate:
                return await self._views(title, day)
        counts = await asyncio.gather(*(views(t) for _, _, t in people))
        ranked = [(n, y) for (n, y, _), _ in sorted(zip(people, counts), key=lambda p: -p[1])][:self.how_many]
        if any(counts):
            self.kv_set(key, ranked)     # cache only a real ranking; retry later if page views were down
        return ranked

    async def build(self):
        day = self._today()
        label = f"{day:%b} {day.day}".upper()
        feed = await self._feed(day)
        screen = ("history", "born")[self._i % 2]
        self._i += 1
        if screen == "born":
            people = await self.famous_births(feed, day)
            if people:
                return births_grid(people, label)
        events = self.events(feed, label)
        if not events:
            return None
        n = self.kv(f"onthisday:next:{day.isoformat()}", 0)
        self.kv_set(f"onthisday:next:{day.isoformat()}", n + 1)
        return history_grid(events[n % len(events)], label)
