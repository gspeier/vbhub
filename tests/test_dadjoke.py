"""Dad joke: setup, then punchline."""
import asyncio

from vbhub.config import Settings
from vbhub.plugins.dadjoke import DadJokePlugin, split_joke
from vbhub.render import grid_to_text
from vbhub.store import Store


def test_dad_joke_setup_then_punchline():
    assert split_joke("Why did the scarecrow win an award? Because he was outstanding in his field.") == \
        ("Why did the scarecrow win an award?", "Because he was outstanding in his field.")
    assert split_joke("I'm reading a book on anti-gravity.")[1] is None
    p = DadJokePlugin(Settings(plugins=["dadjoke"]), None, Store(":memory:"))
    jokes = iter([{"id": "x", "joke": "Why did the scarecrow win an award? Because he was outstanding in his field."},
                  {"id": "x", "joke": "Why did the scarecrow win an award? Because he was outstanding in his field."},
                  {"id": "y", "joke": "What do you call a fake noodle? An impasta."}])

    async def fake(url, params=None, ttl=0, headers=None):
        return next(jokes)
    p.fetch_json = fake
    setup, punch = asyncio.run(p.build())                           # the punchline on the next screen
    assert "DAD JOKE" in grid_to_text(setup) and "SCARECROW" in grid_to_text(setup)
    assert "OUTSTANDING" in grid_to_text(punch)
    setup, punch = asyncio.run(p.build())
    assert "IMPASTA" not in grid_to_text(setup) and "IMPASTA" in grid_to_text(punch)   # repeat skipped
