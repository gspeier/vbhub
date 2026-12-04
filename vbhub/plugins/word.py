"""Word of the day in another language: one word or travel phrase a day, with how to say it.

Italian by default (for the trip), from vbhub/plugins/data/words-italian.json: 109 words and
phrases, heavy on what you need in a restaurant, a train station and a piazza. The same word all
day, a new one each morning; they come in a shuffled but fixed order, so every one shows before
any repeats.

    █ █ █ PAROLA DEL GIORNO
         BUONGIORNO
        (BWON-JOR-NO)
        GOOD MORNING
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import random
from pathlib import Path

from .. import charset
from ..options import Opt
from ..render import RenderError, render_lines
from .base import Plugin

log = logging.getLogger("vbhub.word")
DATA = Path(__file__).parent / "data"
LANGUAGES = {       # flag colors, and "word of the day" in that language
    "italian": (("green", "white", "red"), "PAROLA DEL GIORNO"),
    "french": (("blue", "white", "red"), "MOT DU JOUR"),
    "spanish": (("red", "yellow", "red"), "PALABRA DEL DIA"),
    "german": (("black", "red", "yellow"), "WORT DES TAGES"),
}


def flag(colors) -> str:
    """Flag tiles. White means the board's own white: a blank flap on a white board."""
    out = ""
    for c in colors:
        if c == "white":
            out += " " if charset.WHITE_BOARD else "{white}"
        elif c == "black":
            out += "{white}" if charset.WHITE_BOARD else " "     # {white} shows black on a white board
        else:
            out += "{" + c + "}"
    return out


def word_grid(w: dict, language: str):
    colors, title = LANGUAGES.get(language, ((), f"{language.upper()} WORD"))
    head = (flag(colors) + " " if colors else "") + title
    return render_lines([head, "", w["word"].upper(), f"({w['say'].upper()})", w["means"].upper(), ""],
                        strict=True).grid


class WordPlugin(Plugin):
    name = "word"
    title = "Italian word of the day"
    about = "Word of the day (bundled list)"
    options = [Opt("word_language", "italian", "Another language needs its own words-<language>.json in "
                   "vbhub/plugins/data/ or the hub's folder")]

    @property
    def language(self) -> str:
        return self.get("word_language").lower()

    def _path(self) -> Path:
        name = f"words-{self.language}.json"
        return Path(name) if Path(name).exists() else DATA / name

    def words(self) -> list[dict]:
        path = self._path()
        if not path.exists():
            raise ValueError(f"no word list for {self.language} ({path.name})")
        good = []
        for w in json.loads(path.read_text()).get("words", []):
            try:
                word_grid(w, self.language)
                good.append(w)
            except (RenderError, KeyError) as e:
                log.warning("skipping word (%s): %s", e, str(w)[:60])
        random.Random(7).shuffle(good)          # nosec B311: a fixed, non-secret display order
        return good

    def word_for(self, day: dt.date) -> dict | None:
        words = self.words()
        return words[day.toordinal() % len(words)] if words else None

    async def build(self):
        w = self.word_for(self.today())
        return word_grid(w, self.language) if w else None
