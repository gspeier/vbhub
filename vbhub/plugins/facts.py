"""Random facts about your favorite things, from an editable JSON file.

The file is re-read on every rotation, so edits show up without a restart.
Facts are shown in a shuffled order and don't repeat until every one has been shown.
A fact must fit in 5 rows of 22 (about 100 characters); longer ones are skipped with a warning.

New facts every day: each morning the hub picks fresh ones out of Wikipedia articles about each
topic (see wikifacts.py). Those come first; every third fact is one of the hand-picked ones in the
JSON file, so favorites still turn up. A fresh fact is never shown twice.

Config:
  VBHUB_FACTS_FILE     path to your facts.json (default ./facts.json if present, else the bundled starter set)
  VBHUB_FACTS_TOPICS   optional comma-separated subset of topics
  VBHUB_FACTS_WIKI     false = only the hand-picked facts
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import random
import time
from pathlib import Path

from ..render import RenderError, render_lines, render_text
from . import wikifacts
from .base import Plugin

log = logging.getLogger("vbhub.facts")
BUNDLED = Path(__file__).parent / "data" / "facts.json"


def fact_id(f: dict) -> str:
    return hashlib.sha1(f"{f.get('topic')}|{f['text']}".encode(), usedforsecurity=False).hexdigest()[:10]


def fact_grid(fact: dict, topics: dict):
    t = topics.get(fact.get("topic"), {})
    color = t.get("color", "white")
    header = render_lines([f"{{{color}}} {t.get('label', str(fact.get('topic', 'FUN FACT')).upper())} {{{color}}}"], rows=1).grid
    body = render_text(fact["text"], rows=5, strict=True).grid
    return header + body


def load_facts(path: Path, only_topics: set[str] | None = None) -> tuple[dict, list[dict]]:
    data = json.loads(path.read_text())
    topics, good = data.get("topics", {}), []
    for f in data.get("facts", []):
        if only_topics and f.get("topic") not in only_topics:
            continue
        try:
            fact_grid(f, topics)
            good.append(f)
        except (RenderError, KeyError) as e:
            log.warning("skipping fact (%s): %s", e, str(f)[:80])
    return topics, good


class FactsPlugin(Plugin):
    name = "facts"

    def _path(self) -> Path:
        p = self.settings.opt("facts_file")
        if p:
            return Path(p)
        return Path("facts.json") if Path("facts.json").exists() else BUNDLED

    _retry_at = 0.0

    def _kv(self, key, default):
        return self.store.kv_get(f"facts:{key}", default) if self.store else default

    def _kv_set(self, key, value) -> None:
        if self.store:
            self.store.kv_set(f"facts:{key}", value)

    async def fresh_facts(self, topics: dict, only: set[str] | None) -> list[dict]:
        """Today's facts from Wikipedia, gathered once a day."""
        if not self.settings.opt_bool("facts_wiki", True):
            return []
        today = dt.datetime.now(self.settings.zone).date().isoformat()
        saved = self._kv("fresh", {})
        if saved.get("day") == today or time.time() < self._retry_at:
            return saved.get("facts", [])
        recent = self._kv("articles", [])
        rng = random.Random()                     # nosec B311: picks articles, nothing secret
        found, read = [], []
        for topic, meta in topics.items():
            if only and topic not in only:
                continue
            for title in wikifacts.pick_articles(topic, meta.get("wiki"), recent, 2, rng):
                try:
                    text = await wikifacts.article_text(self, title)
                except Exception as e:  # noqa: BLE001  one missing article shouldn't stop the rest
                    log.info("facts: couldn't read %s (%s)", title, e)
                    continue
                read.append(title)
                found += [{"topic": topic, "text": t} for t in wikifacts.good_facts(text, title, topic, 3)]
        if not read:
            self._retry_at = time.time() + 3600   # Wikipedia unreachable: try again in an hour
            return saved.get("facts", [])
        random.shuffle(found)
        self._kv_set("fresh", {"day": today, "facts": found})
        self._kv_set("articles", (recent + read)[-30:])
        return found

    async def build(self):
        only = {t.strip() for t in str(self.settings.opt("facts_topics", "")).split(",") if t.strip()} or None
        topics, facts = load_facts(self._path(), only)
        k = self._i
        self._i += 1
        if k % 3 != 2 or not facts:                # two fresh facts, then a hand-picked one
            shown = self._kv("shown", [])
            for f in await self.fresh_facts(topics, only):
                fid = fact_id(f)
                if fid not in shown:
                    self._kv_set("shown", (shown + [fid])[-1000:])
                    return fact_grid(f, topics)
        if not facts:
            return None
        by_id = {fact_id(f): f for f in facts}
        bag = [i for i in (self.store.kv_get("facts:bag", []) if self.store else []) if i in by_id]
        if not bag:
            bag = list(by_id)
            random.shuffle(bag)
        pick = bag.pop(0)
        if self.store:
            self.store.kv_set("facts:bag", bag)
        return fact_grid(by_id[pick], topics)
