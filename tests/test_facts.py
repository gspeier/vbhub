"""Favorite-things facts and fresh ones from Wikipedia."""
import asyncio

import httpx

from vbhub.config import Settings
from vbhub.plugins import wikifacts
from vbhub.plugins.facts import BUNDLED, FactsPlugin, load_facts
from vbhub.render import grid_to_text
from vbhub.store import Store


def test_every_starter_fact_fits():
    import json
    total = len(json.loads(BUNDLED.read_text())["facts"])
    _, good = load_facts(BUNDLED)
    assert len(good) == total


def test_facts_dont_repeat_until_all_shown():
    s = Settings(plugins=["facts"])
    p = FactsPlugin(s, None, Store(":memory:"))
    _, facts = load_facts(BUNDLED)
    seen = [grid_to_text(asyncio.run(p.build())) for _ in facts]
    assert len(set(seen)) == len(facts)


OK_COMPUTER = """OK Computer is the third studio album by the English rock band Radiohead, released on 21 May 1997.
== Background ==
In 1995, Radiohead toured in support of their second album, The Bends (1995). It was recorded with Nigel Godrich.
However, the band struggled. They recorded much of it in St. Catherine's Court, a mansion near Bath.
OK Computer debuted at number one on the UK Albums Chart. Radiohead won the Grammy Award for Best Alternative Music Album in 1998.
The album has sold more than 7.8 million copies worldwide and is often cited as one of the greatest albums ever made, by critics, by fans, by peers, by everyone.
"Paranoid Android" was released as the first single: it reached number three in the U.K.
OK Computer was added to the US National Recording Registry in 2015.
"""


def wiki_plugin(monkeypatch, fail=False):
    monkeypatch.setenv("VBHUB_FACTS_WIKI", "true")
    monkeypatch.setenv("VBHUB_FACTS_TOPICS", "radiohead")
    calls = []

    def handler(req):
        calls.append(req.url.params.get("titles"))
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={"query": {"pages": [{"title": "x", "extract": OK_COMPUTER}]}})

    p = FactsPlugin(Settings(tz="America/Chicago"), httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                    Store(":memory:"))
    return p, calls


def test_picks_short_standalone_interesting_sentences():
    got = wikifacts.good_facts(OK_COMPUTER, "OK Computer", "radiohead", limit=10)
    assert "OK Computer debuted at number one on the UK Albums Chart." in got
    assert "OK Computer was added to the US National Recording Registry in 2015." in got
    assert "Radiohead won the Grammy Award for Best Alternative Music Album in 1998." in got
    assert not any(s.startswith(("It ", "However", "They")) for s in got)     # not standalone
    assert not any("7.8 million" in s for s in got)                              # too long for the board
    assert not any("Paranoid" in s for s in got)                                 # quotes and a colon
    assert all(wikifacts.fits(s) for s in got)


def test_sentences_handle_abbreviations_and_brackets():
    s = wikifacts.sentences("The U.S. Billboard 200 ranked it first (in 1997). It sold well.")
    assert s == ["The US Billboard 200 ranked it first.", "It sold well."]


def test_fresh_facts_first_then_a_favorite_and_never_repeat(monkeypatch):
    p, calls = wiki_plugin(monkeypatch)
    shown = [grid_to_text(asyncio.run(p.build())) for _ in range(6)]
    assert len(calls) == 2                                       # two articles, once a day
    assert all("RADIOHEAD" in s for s in shown)
    squash = lambda t: "".join(t.upper().replace("'", "").replace("|", "").split())
    fresh = {squash(f) for f in wikifacts.good_facts(OK_COMPUTER, "OK Computer", "radiohead", 10)}
    hits = [next((f for f in fresh if f in squash(s)), None) for s in shown]
    assert hits[0] and hits[1] and not hits[2]                   # two fresh, then a hand-picked fact
    assert len({h for h in hits if h}) == len([h for h in hits if h])   # fresh ones don't repeat


def test_wikipedia_down_falls_back_to_favorites(monkeypatch):
    p, calls = wiki_plugin(monkeypatch, fail=True)
    assert "RADIOHEAD" in grid_to_text(asyncio.run(p.build()))
    asyncio.run(p.build())
    assert len(calls) == 2                                       # waits an hour before trying again
