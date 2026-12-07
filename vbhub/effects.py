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
    """A fast preset for the hub's big moments (touchdowns, the morning summary, alerts)."""
    if not Settings.get("transitions"):
        return None
    t = TRANSITIONS.get(name)
    return dict(t) if t else None


# Everyday transitions, named as in the Vestaboard app. The app's own transition setting only applies
# to messages sent through Vestaboard's cloud, never to the Local API, so the hub sends its own with
# every message. Classic is the board's original all-at-once flip (no transition sent).
STYLES = {"classic": None, "wave": "column", "drift": "reverse-column", "curtain": "edges-to-center",
          "row": "row", "diagonal": "diagonal"}
# Milliseconds between steps. Fast: steps overlap for a quick, fluid change. Gentle: roughly one step
# settles before the next starts, which is quieter. Change it with VBHUB_TRANSITION_STEP_MS.
SPEEDS = {
    "fast": {"column": 60, "reverse-column": 60, "edges-to-center": 120, "row": 150, "diagonal": 80},
    "gentle": {"column": 400, "reverse-column": 400, "edges-to-center": 700, "row": 1200, "diagonal": 350},
}
CLASSIC: dict = {}          # an explicit "no transition", so the default doesn't fill it in


def style(name: str | None, speed: str | None = None) -> dict | None:
    """The Local API transition for an app-style name ("wave", "curtain", ...): CLASSIC for classic,
    None for an unknown name or when transitions are turned off."""
    if not Settings.get("transitions") or not name:
        return None
    name = name.strip().lower()
    if name not in STYLES:
        return None
    strategy = STYLES[name]
    if strategy is None:
        return CLASSIC
    step = Settings.get("transition_step_ms") or SPEEDS[speed or Settings.get("transition_speed")][strategy]
    return {"strategy": strategy, "step_interval_ms": int(step)}


def style_for(source: str) -> str:
    """The everyday transition for a message from this source: VBHUB_TRANSITION_FOR, else VBHUB_TRANSITION.
    'family:jane' matches family:jane, then family; 'plugin:weather' matches weather, then plugin."""
    rules = {}
    for part in Settings.get("transition_for"):
        who, _, how = part.partition("=")
        if who.strip() and how.strip():
            rules[who.strip().lower()] = how.strip().lower()
    source = (source or "").lower()
    head, _, tail = source.partition(":")
    for key in (source, tail if head == "plugin" else head, head):
        if key and key in rules:
            return rules[key]
    return Settings.get("transition")


def for_message(msg) -> dict | None:
    """What a message is sent with: its own transition if it has one, else its source's everyday one."""
    if msg.transition is not None:
        return msg.transition or None
    return style(style_for(msg.source)) or None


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
