import asyncio
import datetime as dt

import httpx

from vbhub.config import Settings
from vbhub.plugins.news import NewsPlugin, age, headline_grid, parse_feed
from vbhub.render import grid_to_text
from vbhub.store import Store

NOW = dt.datetime(2026, 12, 3, 16, 0, tzinfo=dt.timezone.utc)
RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title><![CDATA[BBC News - World]]></title>
<item><title><![CDATA[Earthquake strikes off the coast of Japan, tsunami warning issued]]></title>
<description><![CDATA[Residents told to move to higher ground.]]></description>
<link>https://www.bbc.co.uk/news/articles/a1</link><pubDate>Thu, 03 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title>Senate vote delayed again &amp; talks go on</title>
<link>https://www.bbc.co.uk/news/articles/a2</link><pubDate>Thu, 03 Dec 2026 15:30:00 GMT</pubDate></item>
<item><title><![CDATA[Café owner’s {red} giant pumpkin sets record]]></title>
<link>https://www.bbc.co.uk/news/articles/a3</link><pubDate>Thu, 03 Dec 2026 15:55:00 GMT</pubDate></item>
<item><title>Old story from last week</title>
<link>https://www.bbc.co.uk/news/articles/a4</link><pubDate>Thu, 26 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""


def plugin(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, text=RSS)

    class P(NewsPlugin):
        def _now(self):
            return NOW
    p = P(Settings(tz="America/Chicago"), httpx.AsyncClient(transport=httpx.MockTransport(handler)), Store(":memory:"))
    return p, calls


def test_parse_feed_handles_cdata_entities_and_markup():
    items = parse_feed(RSS)
    assert items[0]["title"].startswith("Earthquake strikes")
    assert items[1]["title"] == "Senate vote delayed again & talks go on"
    assert "{" not in items[2]["title"]                            # can't inject board colors
    assert items[0]["when"] == dt.datetime(2026, 12, 3, 14, 0, tzinfo=dt.timezone.utc)


def test_screen_layout_and_age():
    g = headline_grid("Earthquake strikes off the coast of Japan, tsunami warning issued", "WORLD", "2H AGO")
    t = grid_to_text(g)
    assert len(g) == 6 and 63 in g[0]                               # red tiles around the BBC NEWS header
    assert "BBC NEWS: WORLD" in t and "EARTHQUAKE" in t and "TSUNAMI" in t and t.rstrip().endswith("2H AGO")
    assert age(NOW - dt.timedelta(minutes=5), NOW) == "JUST NOW"
    assert age(NOW - dt.timedelta(minutes=35), NOW) == "35 MIN AGO"
    long = "A very long headline about many different things " * 3
    assert len(headline_grid(long, "", "1H AGO")) == 6              # still six rows; age gives way


def test_takes_turns_skips_old_and_skip_words(monkeypatch):
    p, calls = plugin(monkeypatch, VBHUB_NEWS_FEEDS="world")
    shown = [grid_to_text(asyncio.run(p.build())) for _ in range(4)]
    assert "EARTHQUAKE" in shown[0] and "SENATE" in shown[1] and "PUMPKIN" in shown[2] and "EARTHQUAKE" in shown[3]
    assert not any("OLD STORY" in s for s in shown)                 # older than 24 hours
    assert "CAFE OWNER'S" in shown[2]                               # accents and curly quotes folded
    assert len(calls) == 1                                          # cached between screens
    p2, _ = plugin(monkeypatch, VBHUB_NEWS_FEEDS="world", VBHUB_NEWS_SKIP="senate, election")
    assert not any("SENATE" in grid_to_text(asyncio.run(p2.build())) for _ in range(4))


def test_feed_names(monkeypatch):
    p, _ = plugin(monkeypatch, VBHUB_NEWS_FEEDS="world, technology, nonsense, https://example.org/rss.xml")
    assert [u for _, u in p.feeds()] == ["https://feeds.bbci.co.uk/news/world/rss.xml",
                                         "https://feeds.bbci.co.uk/news/technology/rss.xml",
                                         "https://example.org/rss.xml"]


TOP = """<rss version="2.0"><channel>
<item><title>UK budget row deepens</title><link>https://www.bbc.co.uk/news/articles/u1</link>
<pubDate>Thu, 03 Dec 2026 15:00:00 GMT</pubDate></item>
<item><title><![CDATA[Earthquake strikes off the coast of Japan, tsunami warning issued]]></title>
<link>https://www.bbc.co.uk/news/articles/a1</link><pubDate>Thu, 03 Dec 2026 15:20:00 GMT</pubDate></item>
</channel></rss>"""


SOON = dt.datetime(2026, 12, 3, 14, 30, tzinfo=dt.timezone.utc)      # 30 min after the earthquake story


def alerting(monkeypatch, world=RSS, top=TOP, now=SOON, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    def handler(req):
        return httpx.Response(200, text=top if req.url.path == "/news/rss.xml" else world)

    class P(NewsPlugin):
        def _now(self):
            return now
    return P(Settings(tz="America/Chicago"), httpx.AsyncClient(transport=httpx.MockTransport(handler)), Store(":memory:"))


def test_lead_story_that_bbc_leads_everywhere_cuts_in_once(monkeypatch):
    from vbhub.scheduler import Message
    p = alerting(monkeypatch, VBHUB_NEWS_FEEDS="world")
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and m.priority == 50 and m.hold_seconds == 300 and m.frames
    t = grid_to_text(m.grid)
    assert "BBC: TOP STORY" in t and "EARTHQUAKE" in t
    assert asyncio.run(p.watch()) is None                          # once per story
    shown = [grid_to_text(asyncio.run(p.build())) for _ in range(4)]
    assert "EARTHQUAKE" in shown[0] and "EARTHQUAKE" in shown[2]   # every other news screen for 3 hours
    assert "EARTHQUAKE" not in shown[1] and "EARTHQUAKE" not in shown[3]


def test_no_cut_in_when_old_not_leading_or_skipped(monkeypatch):
    later = SOON + dt.timedelta(hours=1)                           # lead story now 90 minutes old
    assert asyncio.run(alerting(monkeypatch, now=later, VBHUB_NEWS_FEEDS="world").watch()) is None
    quiet_top = TOP.replace("Earthquake strikes", "Something else entirely").replace("articles/a1", "articles/zz")
    assert asyncio.run(alerting(monkeypatch, top=quiet_top, VBHUB_NEWS_FEEDS="world").watch()) is None
    assert asyncio.run(alerting(monkeypatch, VBHUB_NEWS_FEEDS="world", VBHUB_NEWS_SKIP="japan").watch()) is None
    assert asyncio.run(alerting(monkeypatch, VBHUB_NEWS_FEEDS="world", VBHUB_NEWS_ALERTS="false").watch()) is None


def test_breaking_label_or_alert_words_cut_in_and_daily_cap(monkeypatch):
    quiet_top = TOP.replace("Earthquake strikes", "Something else").replace("articles/a1", "articles/zz")
    p = alerting(monkeypatch, top=quiet_top, VBHUB_NEWS_FEEDS="world", VBHUB_NEWS_ALERT_WORDS="tsunami",
                 VBHUB_NEWS_ALERTS_PER_DAY="1")
    assert asyncio.run(p.watch()) is not None
    breaking = RSS.replace("Earthquake strikes", "Breaking: Storm hits").replace("articles/a1", "articles/b1")
    p2 = alerting(monkeypatch, world=breaking, top=quiet_top, VBHUB_NEWS_FEEDS="world", VBHUB_NEWS_ALERT_WORDS="")
    assert asyncio.run(p2.watch()) is not None
    p3 = alerting(monkeypatch, world=breaking.replace("articles/b1", "articles/b2"), top=quiet_top,
                  VBHUB_NEWS_FEEDS="world")
    p3.store = p2.store                                            # p2 already used today's one alert
    assert asyncio.run(p3.watch()) is None                         # cap reached
