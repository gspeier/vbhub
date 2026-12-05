"""Quote of the day."""
import asyncio
import datetime as dt
import json

from vbhub.config import Settings
from vbhub.plugins.facts import BUNDLED as FACTS
from vbhub.plugins.facts import load_facts
from vbhub.plugins.quote import BUNDLED as QUOTES
from vbhub.plugins.quote import QuotePlugin, load_quotes
from vbhub.render import to_ascii


class FakeQuote(QuotePlugin):
    def __init__(self, day):
        super().__init__(Settings(), None)
        self.day = day

    def today(self):
        return self.day


def test_every_quote_and_prince_fact_fits():
    assert len(load_quotes(QUOTES)) == len(json.loads(QUOTES.read_text())["quotes"]) >= 40
    topics, facts = load_facts(FACTS)
    assert topics["prince"]["label"] == "PRINCE"
    assert sum(f["topic"] == "prince" for f in facts) == sum(
        f["topic"] == "prince" for f in json.loads(FACTS.read_text())["facts"]) >= 15


def test_quote_is_the_same_all_day_and_changes_daily():
    p = FakeQuote(dt.date(2026, 12, 2))
    a, b = to_ascii(asyncio.run(p.build())), to_ascii(asyncio.run(p.build()))
    assert a == b and '"' in a
    p.day = dt.date(2026, 12, 3)
    assert to_ascii(asyncio.run(p.build())) != a
    n = len(load_quotes(QUOTES))
    seen = {p.quote_for(dt.date(2026, 1, 1) + dt.timedelta(days=i))["text"] for i in range(n)}
    assert len(seen) == n                                   # every quote before any repeats
