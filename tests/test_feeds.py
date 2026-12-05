"""Good news and science headlines."""
import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.feeds import GoodNewsPlugin
from vbhub.render import grid_to_text
from vbhub.store import Store


def test_good_news_skips_shown_and_filler():
    p = GoodNewsPlugin(Settings(plugins=["goodnews"]), None, Store(":memory:"))
    now = dt.datetime.now(dt.timezone.utc)

    async def fake():
        return [{"title": "Good News in History, December 3", "link": "h", "when": now},
                {"title": "Volunteers plant a million trees", "link": "a", "when": now},
                {"title": "Town builds free library", "link": "b", "when": now}]
    p.items = fake
    a, b, c = (grid_to_text(asyncio.run(p.build())) for _ in range(3))
    assert "GOOD NEWS" in a and "TREES" in a and "LIBRARY" in b and "TREES" in c and "HISTORY" not in a + b + c
