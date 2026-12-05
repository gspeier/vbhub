"""Headlines from BBC News (its free public RSS feeds), one story per screen.

  {red} BBC NEWS: WORLD {red}
  EARTHQUAKE STRIKES OFF
  THE COAST OF JAPAN,
  TSUNAMI WARNING ISSUED

  2H AGO

The top stories of each feed, in BBC's own order, from the last VBHUB_NEWS_MAX_HOURS (default 24).
Screens take turns through the first VBHUB_NEWS_COUNT stories (default 6), so the board doesn't
show the same headline twice in a row.

Big stories cut in. Every 5 minutes the hub checks the lead story of the first feed. It interrupts
the rotation (normal priority, held 5 minutes, with a red flash) when that story is under an hour
old and is either
  - also among BBC's top 5 stories overall (BBC is leading with it everywhere), or
  - labeled breaking, or contains one of VBHUB_NEWS_ALERT_WORDS.
Each story interrupts once, at most VBHUB_NEWS_ALERTS_PER_DAY times a day (default 3). For the next
3 hours that story also comes up every other time the news screen does. Interruptions respect
quiet hours and are dropped if still waiting 2 hours later. VBHUB_NEWS_ALERTS=false turns this off.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import logging
import re
import time

from .. import effects
from ..options import Opt
from ..render import render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .base import Plugin

log = logging.getLogger("vbhub.news")

BBC = "https://feeds.bbci.co.uk/news/"
FEEDS = {
    "top": ("", BBC + "rss.xml"),
    "world": ("WORLD", BBC + "world/rss.xml"),
    "us": ("US", BBC + "world/us_and_canada/rss.xml"),
    "business": ("BUSINESS", BBC + "business/rss.xml"),
    "technology": ("TECH", BBC + "technology/rss.xml"),
    "tech": ("TECH", BBC + "technology/rss.xml"),
    "science": ("SCIENCE", BBC + "science_and_environment/rss.xml"),
    "health": ("HEALTH", BBC + "health/rss.xml"),
    "entertainment": ("ARTS", BBC + "entertainment_and_arts/rss.xml"),
}
ITEM = re.compile(r"<item\b.*?</item>", re.DOTALL | re.IGNORECASE)


def _tag(block: str, name: str) -> str:
    m = re.search(rf"<{name}\b[^>]*>(.*?)</{name}>", block, re.DOTALL | re.IGNORECASE)
    if not m:
        return ""
    text = m.group(1).strip()
    cdata = re.fullmatch(r"<!\[CDATA\[(.*?)\]\]>", text, re.DOTALL)
    text = cdata.group(1) if cdata else text
    text = re.sub(r"<[^>]+>", "", html.unescape(text))      # no markup on the board
    return re.sub(r"\s+", " ", text.replace("{", "(").replace("}", ")")).strip()


def parse_feed(xml: str) -> list[dict]:
    """RSS 2.0 items -> [{"title", "link", "when": aware datetime or None}], in feed order.
    Read with plain patterns, not an XML parser, so a hostile feed can't expand entities."""
    out = []
    for block in ITEM.findall(xml):
        title = _tag(block, "title")
        if not title:
            continue
        when = None
        try:
            when = email.utils.parsedate_to_datetime(_tag(block, "pubDate"))
        except (TypeError, ValueError):
            pass
        out.append({"title": title, "link": _tag(block, "link") or _tag(block, "guid"), "when": when})
    return out


def age(when: dt.datetime | None, now: dt.datetime) -> str:
    if not when:
        return ""
    mins = max(0, int((now - when).total_seconds() // 60))
    if mins < 60:
        return "JUST NOW" if mins < 10 else f"{mins} MIN AGO"
    return f"{mins // 60}H AGO"


def headline_grid(title: str, section: str, ago: str, head: str | None = None):
    head = head or "{red} BBC NEWS" + (f": {section}" if section else "") + " {red}"
    body = render_text(title.upper(), rows=4)
    if body.overflow:                                       # long headline: use the age row too
        body, ago = render_text(title.upper(), rows=5), ""
    tail = render_lines([ago], rows=1).grid if ago else []
    return render_lines([head], rows=1).grid + body.grid + tail


def _words(raw: list[str]) -> list[str]:
    return [w.lower() for w in raw]


def _has(words: list[str], text: str) -> bool:
    return any(re.search(rf"\b{re.escape(w)}", text) for w in words)


BREAKING = re.compile(r"\bbreaking\b", re.IGNORECASE)


class NewsPlugin(Plugin):
    name = "news"
    title = "BBC News"
    about = "Headlines from BBC News (free RSS); big stories cut in"
    options = [
        Opt("news_feeds", ["world"], "Comma-separated: world, us, business, technology, science, health, "
            "entertainment, top (BBC's UK-led top stories), or any full RSS address"),
        Opt("news_skip", [], "Headlines containing any of these words are left out (e.g. election, senate)"),
        Opt("news_max_hours", 24.0, "Only stories from the last this-many hours", low=1),
        Opt("news_count", 6, "Take turns through this many top stories", low=1),
        Opt("news_alerts", True, "Big stories cut in (false = never)"),
        Opt("news_alert_words", [], "A lead story with any of these words cuts in, e.g. tornado, minnesota"),
        Opt("news_alert_minutes", 60.0, "Only stories younger than this cut in", low=1),
        Opt("news_alerts_per_day", 3, "At most this many cut-ins a day", low=0),
    ]
    default_interval = 300

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._feeds: dict[str, tuple[float, str]] = {}

    def feeds(self) -> list[tuple[str, str]]:
        out = []
        for item in self.get("news_feeds") or ["world"]:
            item = item.strip()
            if item.lower() in FEEDS:
                out.append(FEEDS[item.lower()])
            elif item.startswith("https://"):
                out.append(("", item))
            elif item:
                log.warning("VBHUB_NEWS_FEEDS: unknown feed %r", item)
        return out

    async def _text(self, url: str, ttl: float = 900) -> str:
        hit = self._feeds.get(url)
        if hit and time.time() - hit[0] < ttl:              # BBC updates often; 15 minutes is plenty
            return hit[1]
        try:
            r = await self.http.get(url, timeout=20, follow_redirects=True)
            r.raise_for_status()
        except Exception:
            if hit:
                return hit[1]                               # keep showing the last good copy
            raise
        self._feeds[url] = (time.time(), r.text)
        return r.text

    async def stories(self) -> list[dict]:
        now = self.now()
        max_age = dt.timedelta(hours=self.get("news_max_hours"))
        skip = _words(self.get("news_skip"))
        count = self.get("news_count")
        seen, out = set(), []
        for section, url in self.feeds():
            picked = 0
            for s in parse_feed(await self._text(url)):
                low = s["title"].lower()
                if s["when"] and now - s["when"] > max_age:
                    continue
                if _has(skip, low) or low in seen:
                    continue
                seen.add(low)
                out.append({**s, "section": section})
                picked += 1
                if picked >= count:
                    break
        return out

    async def build(self):
        stories = await self.stories()
        if not stories:
            return None
        big = self._big_story()
        k = self.next_turn()
        if big and k % 2 == 0:                              # a big story comes up every other time
            s = big
        else:
            rest = [x for x in stories if not big or x["title"] != big["title"]] or stories
            s = rest[(k // 2 if big else k) % len(rest)]
        return headline_grid(s["title"], s["section"], age(s["when"], self.now()))

    # -- big stories cut in --
    def _big_story(self) -> dict | None:
        b = self.kv("big")
        if not b:
            return None
        when = dt.datetime.fromisoformat(b["when"]) if b.get("when") else None
        if not when or self.now() - when > dt.timedelta(hours=3):
            return None
        return {"title": b["title"], "section": b.get("section", ""), "when": when}

    async def big_news(self) -> dict | None:
        """The lead story, if it's new and BBC is treating it as big (see the module notes)."""
        feeds = self.feeds()
        if not feeds:
            return None
        section, url = feeds[0]
        items = parse_feed(await self._text(url, ttl=240))
        if not items:
            return None
        lead, now = items[0], self.now()
        fresh = self.get("news_alert_minutes")
        if not lead["when"] or now - lead["when"] > dt.timedelta(minutes=fresh):
            return None
        low = lead["title"].lower()
        if _has(_words(self.get("news_skip")), low):
            return None
        flagged = bool(BREAKING.search(lead["title"])) or _has(_words(self.get("news_alert_words")), low)
        if not flagged:
            top_url = FEEDS["top"][1]
            if url == top_url:
                flagged = True                             # the lead of the top-stories feed itself
            else:
                top = parse_feed(await self._text(top_url, ttl=240))[:5]
                flagged = any(t["title"].lower() == low or (t["link"] and t["link"] == lead["link"]) for t in top)
        return {**lead, "section": section} if flagged else None

    async def watch(self):
        if not self.get("news_alerts"):
            return None
        story = await self.big_news()
        if not story:
            return None
        key = story["link"] or story["title"].lower()
        done = self.kv("alerted", [])
        if key in done:
            return None
        today = dt.datetime.now(self.settings.zone).date().isoformat()
        count = self.kv("alerts_on", {})
        if count.get(today, 0) >= self.get("news_alerts_per_day"):
            return None
        self.kv_set("alerted", (done + [key])[-50:])
        self.kv_set("alerts_on", {today: count.get(today, 0) + 1})
        self.kv_set("big", {"title": story["title"], "section": story["section"],
                            "when": story["when"].isoformat()})
        grid = headline_grid(story["title"], story["section"], age(story["when"], self.now()),
                             head="{red}{red} BBC: TOP STORY {red}{red}")
        return Message(grid=grid, priority=PRIORITIES["normal"], hold_seconds=300, ttl_seconds=7200,
                       frames=[(effects.checker("red", "white"), effects.transition("diagonal"))],
                       transition=effects.transition("curtain"), frame_gap=4, key=f"news:{key}")
