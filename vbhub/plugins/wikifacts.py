"""Fresh facts every day, picked out of Wikipedia articles about each topic.

Each day the hub reads a couple of articles per topic (albums, tours, songs, players: see ARTICLES)
and keeps short sentences that stand on their own: they name the subject, don't start with "He",
"It", "However" and the like, fit the board, and have something worth knowing in them (a number,
or a first, only, most, record...). They come straight from the article, so they're as accurate as
Wikipedia, and the same article isn't read again for a couple of weeks.

A topic in facts.json can list its own articles: "topics": {"radiohead": {"wiki": ["OK Computer"]}}.
"""
from __future__ import annotations

import random
import re

from ..render import render_text

API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "vbhub/1.0 (personal Vestaboard hub; https://github.com/gspeier/vbhub)"}

ARTICLES = {
    "radiohead": ["Radiohead", "Pablo Honey", "The Bends", "OK Computer", "Kid A", "Amnesiac (album)",
                  "Hail to the Thief", "In Rainbows", "The King of Limbs", "A Moon Shaped Pool",
                  "Creep (Radiohead song)", "Thom Yorke", "Jonny Greenwood", "Ed O'Brien", "The Smile (band)"],
    "taylor": ["Taylor Swift", "Taylor Swift (album)", "Fearless (Taylor Swift album)", "Speak Now",
               "Red (Taylor Swift album)", "1989 (Taylor Swift album)", "Reputation (album)", "Lover (album)",
               "Folklore (Taylor Swift album)", "Evermore (Taylor Swift album)", "Midnights",
               "The Tortured Poets Department", "The Eras Tour", "Shake It Off", "Love Story (Taylor Swift song)"],
    "eagles": ["Philadelphia Eagles", "Lincoln Financial Field", "Super Bowl LII", "Super Bowl LIX",
               "Veterans Stadium", "Reggie White", "Brian Dawkins", "Chuck Bednarik", "Jalen Hurts",
               "Jason Kelce", "Philly Special", "Fly, Eagles Fly"],
    "yankees": ["New York Yankees", "Yankee Stadium", "Yankee Stadium (1923)", "Babe Ruth", "Lou Gehrig",
                "Joe DiMaggio", "Mickey Mantle", "Yogi Berra", "Derek Jeter", "Mariano Rivera", "Aaron Judge",
                "Murderers' Row", "Monument Park (Yankee Stadium)"],
    "prince": ["Prince (musician)", "Purple Rain (album)", "Purple Rain (film)", "1999 (Prince album)",
               "Sign o' the Times (album)", "Paisley Park", "When Doves Cry", "Little Red Corvette",
               "The Revolution (band)", "Super Bowl XLI halftime show", "First Avenue (nightclub)"],
}
# words that name the topic, so a sentence makes sense on its own
NAMES = {"radiohead": ["radiohead", "yorke", "greenwood", "o'brien", "selway", "godrich"],
         "taylor": ["swift"], "eagles": ["eagles"], "yankees": ["yankees", "yankee"],
         "prince": ["prince", "paisley park", "the revolution"]}

OPENERS = re.compile(r"^(he|she|it|its|they|them|their|his|her|this|these|that|those|however|also|"
                     r"additionally|furthermore|moreover|meanwhile|instead|still|then|later|both|"
                     r"such|another|other|one of these|in addition|in response)\b", re.IGNORECASE)
INTERESTING = re.compile(r"\d|\b(first|only|most|record|largest|biggest|longest|youngest|oldest|"
                         r"best-selling|highest|fastest|never|every|number one|chart|award)\b", re.IGNORECASE)
ABBREVIATIONS = {"U.S.": "US", "U.K.": "UK", "No.": "No", "St.": "St", "Jr.": "Jr", "Sr.": "Sr",
                 "Mr.": "Mr", "Dr.": "Dr", "vs.": "vs", "Inc.": "Inc", "Bros.": "Bros", "Mt.": "Mt",
                 "approx.": "about", "e.g.": "for example", "i.e.": "that is"}


def _core(title: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", title).strip().lower()


def _unabbreviate(line: str) -> str:
    line = line.rstrip()
    for a, b in ABBREVIATIONS.items():
        if line.endswith(a):                                     # "...in the U.K." ends a sentence
            line = line[: -len(a)] + b + "."
        line = line.replace(a, b)
    return line


def sentences(text: str) -> list[str]:
    text = "\n".join(_unabbreviate(line) for line in text.splitlines() if not line.strip().startswith("=="))
    text = re.sub(r"\s*\([^()]*\)", "", text)                   # pronunciations, dates in brackets
    text = re.sub(r"\s+", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text) if s.strip()]


def fits(text: str) -> bool:
    r = render_text(text, rows=5)
    return not r.overflow and not r.warnings


def good_facts(text: str, title: str, topic: str, limit: int = 4) -> list[str]:
    """The best few standalone sentences from one article."""
    names = NAMES.get(topic, [topic]) + [_core(title)]
    picks = []
    for s in sentences(text):
        low = s.lower()
        if not 40 <= len(s) <= 105 or OPENERS.match(s) or not s.endswith("."):
            continue
        if ":" in s or ";" in s or s.count(",") > 3 or '"' in s:
            continue
        if not any(n and n in low for n in names) or not INTERESTING.search(s):
            continue
        if fits(s):
            picks.append(s)
    random.shuffle(picks)
    return picks[:limit]


def pick_articles(topic: str, wiki: list[str] | None, recent: list[str], k: int, rng: random.Random) -> list[str]:
    pool = list(wiki or ARTICLES.get(topic, []))
    fresh = [a for a in pool if a not in recent] or pool
    rng.shuffle(fresh)
    return fresh[:k]


async def article_text(plugin, title: str) -> str:
    params = {"action": "query", "prop": "extracts", "explaintext": "1", "redirects": "1",
              "format": "json", "formatversion": "2", "titles": title}
    data = await plugin.fetch_json(API, params, ttl=86400, headers=HEADERS)
    pages = (data.get("query") or {}).get("pages") or []
    return (pages[0].get("extract") or "") if pages else ""
