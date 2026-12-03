"""Quote of the day, on this day, and the Prince facts."""
import asyncio
import datetime as dt
import json

from vbhub.config import Settings
from vbhub.plugins.facts import BUNDLED as FACTS, load_facts
from vbhub.plugins.onthisday import OnThisDayPlugin, board_text, person_name
from vbhub.plugins.quote import BUNDLED as QUOTES, QuotePlugin, load_quotes
from vbhub.render import grid_to_text, to_ascii
from vbhub.store import Store


def test_every_quote_and_prince_fact_fits():
    assert len(load_quotes(QUOTES)) == len(json.loads(QUOTES.read_text())["quotes"]) >= 40
    topics, facts = load_facts(FACTS)
    assert topics["prince"]["label"] == "PRINCE"
    assert sum(f["topic"] == "prince" for f in facts) == sum(
        f["topic"] == "prince" for f in json.loads(FACTS.read_text())["facts"]) >= 15


class FakeQuote(QuotePlugin):
    def __init__(self, day):
        super().__init__(Settings(), None)
        self.day = day

    def _today(self):
        return self.day


def test_quote_is_the_same_all_day_and_changes_daily():
    p = FakeQuote(dt.date(2026, 12, 2))
    a, b = to_ascii(asyncio.run(p.build())), to_ascii(asyncio.run(p.build()))
    assert a == b and '"' in a
    p.day = dt.date(2026, 12, 3)
    assert to_ascii(asyncio.run(p.build())) != a
    n = len(load_quotes(QUOTES))
    seen = {p.quote_for(dt.date(2026, 1, 1) + dt.timedelta(days=i))["text"] for i in range(n)}
    assert len(seen) == n                                   # every quote before any repeats


FEED = {
    "selected": [
        {"year": 1804, "text": "Napoleon is crowned Emperor of the French in Notre-Dame de Paris.", "pages": []},
        {"year": 1950, "text": "A battle kills thousands during the war.", "pages": []},
        {"year": 1942, "text": "Enrico Fermi's team achieves the first self-sustaining nuclear chain reaction at the University of Chicago, in a reactor built under the stands of a football field, which is very long.", "pages": []},
        {"year": 1993, "text": "Space Shuttle Endeavour launches on the first mission to service the Hubble Space Telescope.", "pages": []},
        {"year": 1999, "text": "Edward wins an award for a bombing-free festival.", "pages": []},
    ],
    "births": [
        {"year": 1981, "text": "Britney Spears, American singer",
         "pages": [{"titles": {"canonical": "Britney_Spears", "normalized": "Britney Spears"}}]},
        {"year": 1968, "text": "Lucy Liu, American actress",
         "pages": [{"titles": {"canonical": "Lucy_Liu", "normalized": "Lucy Liu"}}]},
        {"year": 1859, "text": "Georges Seurat, French painter",
         "pages": [{"titles": {"canonical": "Georges_Seurat", "normalized": "Georges Seurat"}}]},
        {"year": 1900, "text": "Someone Obscure, local official",
         "pages": [{"titles": {"canonical": "Someone_Obscure_(official)", "normalized": "Someone Obscure (official)"}}]},
        {"year": 1950, "text": "Bartholomew Featherstonehaugh-Smythe, very long name",
         "pages": [{"titles": {"canonical": "B", "normalized": "Bartholomew Featherstonehaugh-Smythe"}}]},
    ],
}
VIEWS = {"Britney_Spears": 900000, "Lucy_Liu": 300000, "Georges_Seurat": 120000, "Someone_Obscure_%28official%29": 40}


class FakeToday(OnThisDayPlugin):
    def __init__(self, views_down=False):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.calls, self.views_down = [], views_down

    def _today(self):
        return dt.date(2026, 12, 2)

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(url)
        assert headers and "vbhub" in headers["User-Agent"]
        if "onthisday" in url:
            assert url.endswith("/12/02")
            return FEED
        if self.views_down:
            raise RuntimeError("down")
        title = url.split("/user/")[1].split("/")[0]
        assert url.endswith("/monthly/20261101/20261130")          # last full month
        return {"items": [{"views": VIEWS.get(title, 0)}]}


def test_history_and_births_take_turns():
    p = FakeToday()
    history = to_ascii(asyncio.run(p.build()))
    assert "ON THIS DAY" in history and "DEC 2" in history and "IN 1804, NAPOLEON" in history
    born = to_ascii(asyncio.run(p.build())).splitlines()
    assert "BORN TODAY" in born[1]
    assert [r.strip("|").split()[0] for r in born[2:6]] == ["BRITNEY", "LUCY", "GEORGES", "SOMEONE"]   # most read first
    assert born[2].endswith("1981|") and "FEATHERSTONEHAUGH" not in "".join(born)                     # too long to fit
    nxt = grid_to_text(asyncio.run(p.build()))
    assert "IN 1993" in nxt                                  # next event; the grim one and the long one are skipped
    assert not any("BATTLE" in grid_to_text(asyncio.run(p.build())) for _ in range(4))


def test_births_ranking_is_cached_for_the_day():
    p = FakeToday()
    asyncio.run(p.build()); asyncio.run(p.build())
    views_calls = sum("pageviews" in u for u in p.calls)
    asyncio.run(p.build()); asyncio.run(p.build())
    assert sum("pageviews" in u for u in p.calls) == views_calls


def test_births_still_show_if_page_views_are_down():
    p = FakeToday(views_down=True)
    asyncio.run(p.build())
    assert "BORN TODAY" in to_ascii(asyncio.run(p.build()))


def test_text_cleanup():
    e, dash = chr(0xE9), chr(0x2013)                        # e-acute and an en dash
    assert board_text(f"Fr{e}d{e}ric Chopin {dash} [composer]") == "Frederic Chopin - composer"
    assert person_name({"text": "X, y", "pages": [{"titles": {"normalized": "Ana (singer)"}}]}) == "Ana"


def test_skip_words_match_whole_words_and_stems():
    p = FakeToday()
    texts = [e["text"] for e in p.events(FEED, "DEC 2")]
    assert not any("Edward" in t for t in texts)           # bomb* catches "bombing"
    p.skip = [__import__("re").compile(r"\bwar\b")]
    assert any("Edward" in e["text"] for e in p.events(FEED, "DEC 2"))   # "war" alone doesn't catch Edward or award
