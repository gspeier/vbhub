"""Trivia: the question, then its answer on the next screen."""
import asyncio

from vbhub.config import Settings
from vbhub.plugins.trivia import TriviaPlugin
from vbhub.render import grid_to_text
from vbhub.store import Store


def fake(plugin, handler):
    async def fetch_json(url, params=None, ttl=0, headers=None):
        return handler(url, params or {})
    plugin.fetch_json = fetch_json
    return plugin


# ------------------------------------------------------------------- trivia -----
def test_trivia_asks_then_answers():
    api = {"response_code": 0, "results": [
        {"category": "Entertainment%3A%20Film", "difficulty": "easy",
         "question": "Who%20directed%20the%201993%20film%20%22Jurassic%20Park%22%3F",
         "correct_answer": "Steven%20Spielberg"},
        {"category": "Entertainment%3A%20Japanese%20Anime%20%26%20Manga", "difficulty": "easy",
         "question": "Skip%20me%3F", "correct_answer": "Yes"},
        {"category": "History", "difficulty": "hard", "question": "Too%20hard%3F", "correct_answer": "Yes"}]}
    t = fake(TriviaPlugin(Settings(), None, Store(":memory:")),
             lambda url, p: {"token": "abc"} if "token" in url else api)
    q, a = (grid_to_text(s) for s in asyncio.run(t.build()))      # the answer is the very next screen
    assert "TRIVIA" in q and "JURASSIC PARK" in q and "SPIELBERG" not in q
    assert "ANSWER" in a and "STEVEN SPIELBERG" in a


def test_rotation_shows_the_trivia_answer_right_after_the_question():
    from vbhub.rotation import Rotator
    api = {"response_code": 0, "results": [
        {"category": "Geography", "difficulty": "easy", "question": f"Question%20{n}%3F", "correct_answer": f"Answer%20{n}"}
        for n in (1, 2)]}
    t = fake(TriviaPlugin(Settings(), None, Store(":memory:")), lambda url, p: {"token": "a"} if "token" in url else api)

    class Sched:
        sent, current = [], None

        def submit(self, m):
            self.sent.append(m)
    s = Sched()
    r = Rotator(Settings(), s, {"trivia": t})
    r.config = {"blocks": [], "default": ["trivia"]}
    for _ in range(4):
        asyncio.run(r.step())
    shown = [grid_to_text(m.grid) for m in s.sent]
    assert "QUESTION 1" in shown[0] and "ANSWER 1" in shown[1]
    assert "QUESTION 2" in shown[2] and "ANSWER 2" in shown[3]
