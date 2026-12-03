"""Art: color patterns for idle moments, in the colors of the season.

No text, just tiles. The palette follows the calendar (Christmas red and green in December,
snowy blues in deep winter, Valentine's, St. Patrick's, spring, July 4th, summer, fall,
Halloween, Thanksgiving, New Year's), and the pattern changes every time (stripes, waves,
checks, confetti, frames, chevrons, snowfall, gradients).

White in a palette means the board's own white: a blank flap on a white board, so patterns look
the same on either color of board.

Paintings take turns with the patterns: famous public-domain works redrawn in tiles (see
gallery.py), each followed on the very next screen by a caption with the title, artist, year and
one thing worth knowing about it.

Config:
  VBHUB_ART_THEME   force one palette (e.g. christmas, winter, fall); blank = follow the calendar
  VBHUB_ART_MODE    both (default: paintings and patterns take turns), gallery, or patterns
"""
from __future__ import annotations

import datetime as dt
import math
import random

from .. import charset
from ..render import render_text
from .base import Plugin
from .gallery import GALLERY

ROWS, COLS = 6, 22
# (from month-day, to month-day inclusive, theme): the first match wins, so short holidays come first
SEASONS = [
    ("12-27", "01-02", "newyear"), ("02-07", "02-14", "valentine"), ("03-10", "03-17", "stpatrick"),
    ("07-01", "07-04", "july4"), ("10-20", "10-31", "halloween"), ("11-20", "11-28", "thanksgiving"),
    ("12-01", "12-26", "christmas"), ("01-03", "02-28", "winter"), ("02-29", "02-29", "winter"),
    ("03-01", "05-31", "spring"), ("06-01", "08-31", "summer"), ("09-01", "11-30", "fall"),
]
PALETTES = {
    "christmas": ["red", "green", "white"],
    "newyear": ["yellow", "violet", "white", "blue"],
    "winter": ["blue", "white", "violet"],
    "valentine": ["red", "violet", "white"],
    "stpatrick": ["green", "yellow", "white"],
    "spring": ["green", "yellow", "violet", "blue"],
    "july4": ["red", "white", "blue"],
    "summer": ["yellow", "orange", "blue", "green"],
    "fall": ["orange", "red", "yellow"],
    "halloween": ["orange", "violet", "black"],
    "thanksgiving": ["orange", "yellow", "red", "green"],
}
CODES = {"red": 63, "orange": 64, "yellow": 65, "green": 66, "blue": 67, "violet": 68}


def lit(color: str) -> int:
    """Literal colors: 'white' and 'black' as they look, whatever the board's own color."""
    if color == "white":
        return 0 if charset.WHITE_BOARD else 69
    if color == "black":
        return 70 if charset.WHITE_BOARD else 0
    return CODES[color]


def theme_for(day: dt.date) -> str:
    md = day.strftime("%m-%d")
    for start, end, theme in SEASONS:
        if (start <= md <= end) if start <= end else (md >= start or md <= end):
            return theme
    return "winter"


def stripes(p, rng):
    w = rng.choice([1, 2, 3])
    return [[p[((c + r) // w) % len(p)] for c in range(COLS)] for r in range(ROWS)]


def waves(p, rng):
    amp, period, phase = rng.uniform(0.8, 1.8), rng.uniform(5, 9), rng.uniform(0, 6.3)
    return [[p[int(r + amp * math.sin(c / period * 2 * math.pi + phase)) % len(p)] for c in range(COLS)]
            for r in range(ROWS)]


def checks(p, rng):
    size = rng.choice([1, 2])
    return [[p[((r // size) + (c // size)) % 2 % len(p)] for c in range(COLS)] for r in range(ROWS)]


def confetti(p, rng):
    return [[rng.choice(p) if rng.random() < 0.45 else None for _ in range(COLS)] for _ in range(ROWS)]


def frames(p, rng):
    return [[p[min(r, c, ROWS - 1 - r, COLS - 1 - c) % len(p)] for c in range(COLS)] for r in range(ROWS)]


def chevrons(p, rng):
    return [[p[(abs(c - COLS // 2) // 2 + r) % len(p)] for c in range(COLS)] for r in range(ROWS)]


def snowfall(p, rng):
    flake = "white" if "white" in p else p[-1]
    sky = next(c for c in p if c != flake)
    return [[flake if rng.random() < 0.22 else sky for _ in range(COLS)] for _ in range(ROWS)]


def gradient(p, rng):
    return [[p[min(len(p) - 1, c * len(p) // COLS)] for c in range(COLS)] for _ in range(ROWS)]


PATTERNS = [stripes, waves, checks, confetti, frames, chevrons, snowfall, gradient]


def art_grid(theme: str, seed: int):
    rng = random.Random(seed)          # nosec B311: picks a pattern, nothing secret
    palette = list(PALETTES[theme])
    rng.shuffle(palette)
    if theme == "winter":
        palette = ["blue", "white", "violet"]       # keep snowfall's sky blue
    pattern = rng.choice(PATTERNS)
    rows = pattern(palette, rng)
    return [[0 if v is None else lit(v) for v in row] for row in rows]


LETTERS = {"R": "red", "O": "orange", "Y": "yellow", "G": "green", "B": "blue", "V": "violet",
           "W": "white", "K": "black"}


def painting_grid(work: dict):
    return [[lit(LETTERS[ch]) for ch in row] for row in work["tiles"]]


def caption_grid(work: dict):
    text = f"{work['title']}\n{work['artist']}, {work['year']}\n{work['fact']}"
    return render_text(text, rows=ROWS).grid


class ArtPlugin(Plugin):
    name = "art"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._n = 0
        self._caption = None

    def follow_up(self):
        """The caption for the painting just shown; the rotation puts it up next."""
        out, self._caption = self._caption, None
        return out

    async def build(self):
        now = dt.datetime.now(self.settings.zone)
        theme = str(self.settings.opt("art_theme", "") or "").strip().lower() or theme_for(now.date())
        if theme not in PALETTES:
            theme = theme_for(now.date())
        self._n += 1
        mode = str(self.settings.opt("art_mode", "both") or "both").strip().lower()
        k = self._i
        self._i += 1
        if mode == "gallery" or (mode != "patterns" and k % 2 == 0):
            work = GALLERY[(k if mode == "gallery" else k // 2) % len(GALLERY)]
            self._caption = caption_grid(work)
            return painting_grid(work)
        self._caption = None
        return art_grid(theme, now.toordinal() * 1000 + now.hour * 10 + self._n)
