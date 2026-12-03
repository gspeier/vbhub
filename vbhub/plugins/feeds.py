"""Two lighter feeds to sit beside the BBC: good news, and a science headline.

  {green} GOOD NEWS                 {blue} SCIENCE
  VOLUNTEERS PLANT A MILLION      ASTRONOMERS SPOT WATER
  TREES ALONG THE RIVER           VAPOR ON A DISTANT
                                  EXOPLANET

Each screen shows a headline from the last three days that hasn't been on the board before (both
free RSS feeds, no key).

  VBHUB_GOODNEWS_FEED=https://www.goodnewsnetwork.org/feed/
  VBHUB_SCIENCE_FEED=https://www.sciencedaily.com/rss/top/science.xml
"""
from __future__ import annotations

import datetime as dt
import re

from ..render import render_lines, render_text
from .base import Plugin
from .news import parse_feed

HEADERS = {"User-Agent": "vbhub/1.0 (personal Vestaboard hub; https://github.com/gspeier/vbhub)"}


def fits(title: str) -> bool:
    r = render_text(title.upper(), rows=5)
    return not r.overflow and not r.warnings


def feed_grid(head: str, title: str):
    return render_lines([head], rows=1).grid + render_text(title.upper(), rows=5).grid


class _FeedPlugin(Plugin):
    feed = ""
    head = ""
    skip = re.compile(r"$^")

    async def items(self) -> list[dict]:
        url = str(self.settings.opt(f"{self.name}_feed", self.feed))
        r = await self.http.get(url, headers=HEADERS, timeout=20, follow_redirects=True)
        r.raise_for_status()
        return parse_feed(r.text)

    async def build(self):
        now = dt.datetime.now(dt.timezone.utc)
        seen = self.kv("seen", [])
        fresh = [i for i in await self.items()
                 if (not i["when"] or now - i["when"] <= dt.timedelta(days=3))
                 and not self.skip.search(i["title"]) and fits(i["title"])]
        if not fresh:
            return None
        pick = next((i for i in fresh if (i["link"] or i["title"]) not in seen), None)
        if pick is None:                                            # all shown: start the list over
            pick, seen = fresh[0], []
        self.kv_set("seen", (seen + [pick["link"] or pick["title"]])[-200:])
        return feed_grid(self.head, pick["title"])


class GoodNewsPlugin(_FeedPlugin):
    name = "goodnews"
    feed = "https://www.goodnewsnetwork.org/feed/"
    head = "{green} GOOD NEWS"
    skip = re.compile(r"^(good news in history|quote of the day|word of the day)", re.IGNORECASE)


class SciencePlugin(_FeedPlugin):
    name = "science"
    feed = "https://www.sciencedaily.com/rss/top/science.xml"
    head = "{blue} SCIENCE"
