"""Building blocks for special effects: tile patterns and transition presets."""
from __future__ import annotations

from .charset import COLS, ROWS, tile
from .config import Settings
from .render import Grid, render_text

# Transition presets (board firmware v4.0+). "random" is deliberately absent: on a
# Flagship it can lock the board for minutes.
TRANSITIONS = {
    "wave": {"strategy": "column", "step_interval_ms": 60},
    "drift": {"strategy": "reverse-column", "step_interval_ms": 60},
    "curtain": {"strategy": "edges-to-center", "step_interval_ms": 120},
    "row": {"strategy": "row", "step_interval_ms": 150},
    "diagonal": {"strategy": "diagonal", "step_interval_ms": 80},
}


def transition(name: str) -> dict | None:
    if not Settings.opt_bool("transitions", True):
        return None
    t = TRANSITIONS.get(name)
    return dict(t) if t else None


def _c(color: str) -> int:
    return tile(color, "white")


def solid(color: str) -> Grid:
    return [[_c(color)] * COLS for _ in range(ROWS)]


def checker(c1: str, c2: str) -> Grid:
    a, b = _c(c1), _c(c2)
    return [[a if (r + c) % 2 == 0 else b for c in range(COLS)] for r in range(ROWS)]


def stripe(c1: str, c2: str, offset: int = 0) -> str:
    """A full row of alternating color tokens, for use in render_lines."""
    return "".join("{" + (c1 if (i + offset) % 2 == 0 else c2) + "}" for i in range(COLS))


def framed(text: str, c1: str, c2: str) -> Grid:
    """Text centered inside an alternating two-color border."""
    a, b = _c(c1), _c(c2)
    inner = render_text(text, rows=ROWS - 2, cols=COLS - 2).grid
    grid = [[a if i % 2 == 0 else b for i in range(COLS)]]
    for r, row in enumerate(inner):
        left, right = (b, a) if r % 2 == 0 else (a, b)
        grid.append([left] + row + [right])
    grid.append([b if i % 2 == 0 else a for i in range(COLS)])
    return grid
