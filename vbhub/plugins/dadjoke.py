"""A dad joke, from icanhazdadjoke.com (free, no key): the setup, then the punchline on the next screen.

  {yellow} DAD JOKE
  WHY DID THE SCARECROW
  WIN AN AWARD?
                                 (next screen)
  BECAUSE HE WAS OUTSTANDING
  IN HIS FIELD.

Jokes that don't fit the board, or have been shown before, are skipped.
"""
from __future__ import annotations

import re

from ..render import render_lines, render_text
from .base import Plugin

URL = "https://icanhazdadjoke.com/"
HEADERS = {"Accept": "application/json",
           "User-Agent": "vbhub (personal Vestaboard hub; https://github.com/gspeier/vbhub)"}


def split_joke(joke: str) -> tuple[str, str | None]:
    """'Why ...? Because ...' -> ('Why ...?', 'Because ...'). One-liners come back whole."""
    joke = " ".join(joke.replace("\r", " ").replace("\n", " ").split())
    m = re.match(r"(.+?\?)\s+(.+)", joke)
    if m:
        return m.group(1), m.group(2)
    parts = re.split(r"(?<=[.!])\s+", joke, maxsplit=1)
    return (parts[0], parts[1]) if len(parts) == 2 and len(parts[0]) > 25 else (joke, None)


def fits(text: str, rows: int) -> bool:
    r = render_text(text, rows=rows)
    return not r.overflow and not r.warnings


class DadJokePlugin(Plugin):
    name = "dadjoke"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._punchline = None

    def follow_up(self):
        out, self._punchline = self._punchline, None
        return out

    async def build(self):
        seen = self.kv("seen", [])
        for _ in range(6):
            data = await self.fetch_json(URL, headers=HEADERS)         # a new joke every call
            jid, joke = str(data.get("id") or ""), str(data.get("joke") or "")
            if not joke or jid in seen:
                continue
            setup, punch = split_joke(joke)
            if not fits(setup, 5) or (punch and not fits(punch, 6)):
                continue
            self.kv_set("seen", (seen + [jid])[-500:])
            self._punchline = render_text(punch).grid if punch else None
            return render_lines(["{yellow} DAD JOKE"], rows=1).grid + render_text(setup, rows=5).grid
        return None
