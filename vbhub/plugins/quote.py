"""An inspiring quote of the day: the same quote all day, a different one each day.

Quotes come from vbhub/plugins/data/quotes.json, or your own quotes.json in the hub's folder
(same shape: {"quotes": [{"text": "...", "by": "..."}]}). They cycle in order, so every quote
shows before any repeats. A quote must fit in 5 rows of 22 with the author on the bottom row;
longer ones are skipped with a warning.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

from ..render import RenderError, render_lines, render_text
from ..options import Opt
from .base import Plugin

log = logging.getLogger("vbhub.quote")
BUNDLED = Path(__file__).parent / "data" / "quotes.json"


def quote_grid(q: dict, color: str = "yellow"):
    body = render_text(f"\"{q['text']}\"", rows=5, strict=True).grid
    by = render_lines([(f"{{{color}}} {q['by'].upper()}", "right")], rows=1, strict=True).grid
    return body + by


def load_quotes(path: Path, color: str = "yellow") -> list[dict]:
    good = []
    for q in json.loads(path.read_text()).get("quotes", []):
        try:
            quote_grid(q, color)
            good.append(q)
        except (RenderError, KeyError) as e:
            log.warning("skipping quote (%s): %s", e, str(q)[:80])
    return good


class QuotePlugin(Plugin):
    name = "quote"
    title = "Quote of the day"
    about = "Quote of the day: copy vbhub/plugins/data/quotes.json to ./quotes.json to use your own"
    options = [
        Opt("quotes_file", "", "Your own quotes.json (default ./quotes.json if present, else the bundled set)",
            advanced=True),
        Opt("quote_color", "yellow", "Color of the tiles beside the author"),
    ]

    def _path(self) -> Path:
        p = self.get("quotes_file")
        if p:
            return Path(p)
        return Path("quotes.json") if Path("quotes.json").exists() else BUNDLED

    def quote_for(self, day: dt.date) -> dict | None:
        quotes = load_quotes(self._path(), self.color)
        return quotes[day.toordinal() % len(quotes)] if quotes else None

    @property
    def color(self) -> str:
        return self.get("quote_color")

    async def build(self):
        q = self.quote_for(self.today())
        return quote_grid(q, self.color) if q else None
