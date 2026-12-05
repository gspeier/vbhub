"""Multi-frame animations the hub plays itself, for the big moments only.

The board's own transitions (wave, curtain, diagonal...) change how one message flips in. These
are different: the hub sends a few complete frames in a row, then the real message.

  slot_machine  reels of random letters spin, then lock column by column into the message
  confetti      colored tiles rain down, the message appears through them, then they clear
  fireworks     a couple of launches, bursts of color, sparks, then the message
  typewriter    the message is typed out in a few steps
  dissolve      the old message breaks up and the new one fills in, tile by tile

Which moments animate:
  NFL       kickoff: slot machine    touchdown: fireworks    win: confetti
  MLB       home run: fireworks      win: confetti
  teams     goal / touchdown: fireworks                      win: confetti
  releases, tours   a new album or new tour dates: slot machine
  news      BBC top story: typewriter
  aurora    northern lights now: dissolve      skywatch   tonight in the sky: dissolve
  calendar  countdown milestones: confetti     occasions  birthday and holiday celebrations: confetti
  smoker    the meat is ready: slot machine
Everything else (the rotation, weather alerts, family posts) just flips in.

They only run on the local connection: the cloud API takes one message every 15 seconds, so
there it skips straight to the message.

  VBHUB_ANIMATIONS=true          false turns them all off
  VBHUB_ANIMATION_GAP=2.5        seconds between frames; split-flaps need a moment to settle
  VBHUB_ANIMATE=news=off,smoker=confetti     change or turn off one plugin's animation
"""
from __future__ import annotations

import random

from .charset import BLANK, COLS, ROWS, tile
from .config import Settings
from .render import Grid, blank_grid

NAMES = ("red", "orange", "yellow", "green", "blue", "violet", "white")
REEL = list(range(1, 37)) + [40, 37]          # A-Z, 0-9, $ and !
MAX_FRAMES = 6


def _copy(g: Grid | None) -> Grid:
    return [list(r) for r in g] if g else blank_grid()


def _colors() -> list[int]:
    """Tile colors for this board (white becomes black on a white board, so it still shows)."""
    return [tile(c) for c in NAMES]


def _cells() -> list[tuple[int, int]]:
    return [(r, c) for r in range(ROWS) for c in range(COLS)]


def slot_machine(final: Grid, before: Grid | None, rng: random.Random) -> list[Grid]:
    frames, colors = [], _colors()
    for locked in (0, 6, 11, 17):
        g = _copy(final)
        for r in range(ROWS):
            for c in range(locked, COLS):
                g[r][c] = rng.choice(REEL) if rng.random() > 0.12 else rng.choice(colors)
        frames.append(g)
    return frames


def confetti(final: Grid, before: Grid | None, rng: random.Random) -> list[Grid]:
    frames, g, colors = [], _copy(before), _colors()
    cells = _cells()
    rng.shuffle(cells)
    shown = 0
    for share in (0.15, 0.35, 0.6):
        upto = int(len(cells) * share)
        for r, c in cells[shown:upto]:
            g[r][c] = rng.choice(colors)
        shown = upto
        frames.append(_copy(g))
    through = _copy(final)                     # the message, with confetti still in the gaps
    for r, c in cells[: int(len(cells) * 0.3)]:
        if through[r][c] == BLANK:
            through[r][c] = rng.choice(colors)
    frames.append(through)
    return frames


SMALL = [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (0, -2), (0, 2)]
BIG = [(-2, 0), (2, 0), (0, -4), (0, 4), (-1, -2), (-1, 2), (1, -2), (1, 2), (-2, -3), (-2, 3), (2, -3), (2, 3)]


def _paint(g: Grid, r: int, c: int, shape, color: int) -> None:
    for dr, dc in shape:
        if 0 <= r + dr < ROWS and 0 <= c + dc < COLS:
            g[r + dr][c + dc] = color


def fireworks(final: Grid, before: Grid | None, rng: random.Random) -> list[Grid]:
    spots = [(2, c + rng.randint(-1, 1)) for c in (4, 11, 18)]
    colors, white = rng.sample(_colors()[:6], 3), tile("white")
    launch, small, big, sparks = blank_grid(), blank_grid(), blank_grid(), blank_grid()
    for (r, c), col in zip(spots, colors):
        launch[ROWS - 1][c] = launch[ROWS - 2][c] = col
        launch[ROWS - 3][c] = white
        _paint(small, r, c, SMALL, col)
        _paint(big, r, c, BIG, col)
        big[r][c] = white
        _paint(sparks, r + 1, c, [(dr, dc) for dr, dc in BIG if rng.random() < 0.4], col)
    return [launch, small, big, sparks]


def typewriter(final: Grid, before: Grid | None, rng: random.Random) -> list[Grid]:
    filled = [(r, c) for r, c in _cells() if final[r][c] != BLANK]
    if not filled:
        return []
    frames, g = [blank_grid()], blank_grid()
    steps = 3
    for i in range(1, steps + 1):
        for r, c in filled[(i - 1) * len(filled) // (steps + 1): i * len(filled) // (steps + 1)]:
            g[r][c] = final[r][c]
        frames.append(_copy(g))
    return frames


def dissolve(final: Grid, before: Grid | None, rng: random.Random) -> list[Grid]:
    g = _copy(before)
    diff = [(r, c) for r, c in _cells() if g[r][c] != final[r][c]]
    if not diff:
        return []
    rng.shuffle(diff)
    frames = []
    for i in (1, 2, 3):
        for r, c in diff[(i - 1) * len(diff) // 4: i * len(diff) // 4]:
            g[r][c] = final[r][c]
        frames.append(_copy(g))
    return frames


ANIMATIONS = {"slot_machine": slot_machine, "confetti": confetti, "fireworks": fireworks,
              "typewriter": typewriter, "dissolve": dissolve}


def enabled() -> bool:
    try:
        return Settings.get("animations")
    except ValueError:
        return True


def gap() -> float:
    try:
        return max(0.0, float(Settings.get("animation_gap")))
    except (TypeError, ValueError):
        return 2.5


# Moments whose plugin doesn't pick an animation itself: plugin -> (key prefix, animation).
# A message matches when its key starts with the prefix, or (prefix None) when it carries effect
# frames, which only celebrations do; so routine screens from the same plugin never animate.
DEFAULTS = {
    "news": ("news:", "typewriter"),          # BBC top story
    "aurora": ("aurora:", "dissolve"),        # northern lights now
    "skywatch": ("skywatch:", "dissolve"),    # tonight in the sky
    "calendar": ("milestone:", "confetti"),   # countdown milestones
    "occasions": (None, "confetti"),          # birthday and holiday celebrations
    "smoker": (None, "slot_machine"),         # the meat is ready
}


def overrides() -> dict[str, str]:
    out = {}
    for part in Settings.get("animate"):
        name, _, anim = part.partition("=")
        if name.strip() and anim.strip():
            out[name.strip().lower()] = anim.strip().lower()
    return out


def choose(msg) -> str | None:
    """The animation for a message: the plugin's own choice, or the default for that moment,
    either one changed or turned off by VBHUB_ANIMATE."""
    source = str(getattr(msg, "source", "") or "")
    plugin = source.split(":", 1)[1] if source.startswith("plugin:") else ""
    anim = getattr(msg, "animation", None)
    if not anim and plugin in DEFAULTS:
        prefix, default = DEFAULTS[plugin]
        key = str(getattr(msg, "key", "") or "")
        if (prefix and key.startswith(prefix)) or (prefix is None and getattr(msg, "frames", None)):
            anim = default
    if anim and plugin:
        anim = overrides().get(plugin, anim)
    return anim if anim in ANIMATIONS else None


def frames_for(name: str | None, final: Grid, before: Grid | None = None, seed: int | None = None) -> list[Grid]:
    """The frames to show before `final`, or [] if animations are off or the name is unknown."""
    fn = ANIMATIONS.get(name or "")
    if not fn or not enabled():
        return []
    return fn(final, before, random.Random(seed))[:MAX_FRAMES]
