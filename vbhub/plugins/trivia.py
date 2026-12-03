"""Trivia with the answer held back: the question shows first, and the answer comes the next
time trivia's turn comes around (at least VBHUB_TRIVIA_ANSWER_AFTER minutes later, default 5).

Questions come from the Open Trivia Database (opentdb.com: free, no key), in batches of 50,
never repeating until the whole database has been seen. Only questions short enough for the
board are used. Easy and medium only, unless you change VBHUB_TRIVIA_DIFFICULTY.

    █ TRIVIA          FILM         █ ANSWER           FILM
    WHO DIRECTED THE 1993           WHO DIRECTED THE 1993
    FILM JURASSIC PARK?             FILM JURASSIC PARK?

                                    STEVEN SPIELBERG

Config:
  VBHUB_TRIVIA_DIFFICULTY      comma-separated: easy, medium, hard (default easy,medium)
  VBHUB_TRIVIA_CATEGORY        an opentdb category number, e.g. 22 (geography); blank = any
  VBHUB_TRIVIA_ANSWER_AFTER    minutes before the answer can show (default 5)
"""
from __future__ import annotations

import logging
import time
from urllib.parse import unquote

from ..render import RenderError, lr, render_lines, render_text
from .base import Plugin
from .onthisday import board_text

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

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.levels = [d.strip().lower() for d in str(self.settings.opt("trivia_difficulty", "easy,medium")).split(",") if d.strip()]
        self.delay = float(self.settings.opt("trivia_answer_after", 5)) * 60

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
        if self.settings.opt("trivia_category"):
            params["category"] = str(self.settings.opt("trivia_category"))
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
        cur = self.kv("current")
        if cur and cur.get("state") == "asked":
            if time.time() - cur.get("at", 0) >= self.delay:
                self.kv_set("current", {**cur, "state": "answered"})
                return answer_grid(cur)
            return question_grid(cur)                 # too soon: give everyone a bit longer
        queue = self.kv("queue", [])
        if not queue:
            queue = await self._refill()
            if not queue:
                return None
        q, queue = queue[0], queue[1:]
        self.kv_set("queue", queue)
        self.kv_set("current", {**q, "state": "asked", "at": time.time()})
        return question_grid(q)
