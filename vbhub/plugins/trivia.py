"""Trivia: the question, then the answer on the very next screen (one rotation turn later, about
2 1/2 minutes to think).

Questions come from the Open Trivia Database (opentdb.com: free, no key), in batches of 50,
never repeating until the whole database has been seen. Only questions short enough for the
board are used. Easy and medium only, unless you change VBHUB_TRIVIA_DIFFICULTY.

    █ TRIVIA          FILM         █ ANSWER           FILM
    WHO DIRECTED THE 1993           WHO DIRECTED THE 1993
    FILM JURASSIC PARK?             FILM JURASSIC PARK?

                                    STEVEN SPIELBERG
"""
from __future__ import annotations

import logging
from urllib.parse import unquote

from ..fmt import board_text
from ..options import Opt
from ..render import RenderError, lr, render_lines, render_text
from .base import Plugin, Screens

log = logging.getLogger("vbhub.trivia")
API = "https://opentdb.com/api.php"
SESSION_URL = "https://opentdb.com/api_token.php"   # a session id that stops repeats
SKIP_CATEGORIES = ("japanese anime", "cartoon")   # mostly unguessable for a family board


def category(c: str) -> str:
    """'Entertainment: Film' -> 'FILM'; 'Science & Nature' -> 'SCIENCE & NATURE'."""
    return board_text(c.split(":")[-1]).upper()


def question_grid(q: dict):
    head = render_lines([lr("{violet} TRIVIA", q["cat"][:13])], rows=1).grid
    return head + render_text(q["q"], rows=5, strict=True).grid


def answer_grid(q: dict):
    head = render_lines([lr("{violet} ANSWER", q["cat"][:13])], rows=1).grid
    try:
        body = render_text(q["q"], rows=3, strict=True, valign="top").grid
    except RenderError:
        body = render_lines(["", "", ""], rows=3).grid             # a long question: answer only
    return head + body + render_text(q["a"], rows=2, strict=True, valign="bottom").grid


def usable(q: dict) -> bool:
    try:
        question_grid(q)
        answer_grid(q)
        return True
    except RenderError:
        return False


class TriviaPlugin(Plugin):
    name = "trivia"
    title = "Trivia"
    about = "Trivia (Open Trivia Database, no key): the question, then the answer on the next screen"
    options = [
        Opt("trivia_difficulty", ["easy", "medium"], "Any of easy, medium, hard, comma-separated"),
        Opt("trivia_category", 0, "An opentdb.com category number, e.g. 22 (geography); blank = any",
            example="", low=0),
    ]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.levels = [d.lower() for d in self.get("trivia_difficulty")]

    async def _token(self, renew: bool = False) -> str:
        tok = self.kv("token")
        if tok and not renew:
            return tok
        data = await self.fetch_json(SESSION_URL, {"command": "request"})
        tok = data.get("token", "")
        self.kv_set("token", tok)
        return tok

    async def _refill(self) -> list[dict]:
        params = {"amount": 50, "type": "multiple", "encode": "url3986", "token": await self._token()}
        if self.get("trivia_category"):
            params["category"] = str(self.get("trivia_category"))
        data = await self.fetch_json(API, params)
        code = data.get("response_code")
        if code in (3, 4):          # token unknown or every question seen: start a fresh token
            params["token"] = await self._token(renew=True)
            data = await self.fetch_json(API, params)
        out = []
        for r in data.get("results") or []:
            cat = unquote(r.get("category", ""))
            if unquote(r.get("difficulty", "")) not in self.levels or any(s in cat.lower() for s in SKIP_CATEGORIES):
                continue
            q = {"q": board_text(unquote(r.get("question", ""))), "a": board_text(unquote(r.get("correct_answer", ""))),
                 "cat": category(cat)}
            if q["q"] and q["a"] and usable(q):
                out.append(q)
        return out

    async def build(self):
        queue = self.kv("queue", [])
        if not queue:
            queue = await self._refill()
            if not queue:
                return None
        q, queue = queue[0], queue[1:]
        self.kv_set("queue", queue)
        return Screens(question_grid(q), answer_grid(q))            # the answer on the very next turn
