"""Golden screens: a refactoring safety net.

Every screen a plugin produces while the test suite runs (from build(), watch() and handle_event())
is written down, per test, as the text the board would show, plus the priority,
hold, key and animation of anything that interrupts. Record once, refactor, then check: any
screen that comes out different fails the test that produced it, with a diff.

    VBHUB_GOLDEN=record pytest      # write tests/.golden/screens.json
    VBHUB_GOLDEN=check pytest       # compare against it

Off by default. The recording isn't committed: some screens depend on today's date, so it's only
good for the day it was made. Record right before a refactor and check right after.
"""
from __future__ import annotations

import functools
import inspect
import json
import os
import random
import re
from pathlib import Path

MODE = os.environ.get("VBHUB_GOLDEN", "").lower()
FILE = Path(__file__).parent / ".golden" / "screens.json"
_saved: dict | None = None


def saved() -> dict:
    global _saved
    if _saved is None:
        _saved = json.loads(FILE.read_text()) if FILE.exists() else {}
    return _saved


def describe(out) -> list[str]:
    """What the board would show for one plugin result, as plain text."""
    from vbhub.plugins import base
    from vbhub.plugins.base import to_grid
    Screens = getattr(base, "Screens", ())
    from vbhub.render import to_ascii
    from vbhub.scheduler import Message
    if out is None:
        return []
    if Screens and isinstance(out, Screens):
        return [line for s in out for line in describe(s)]
    if isinstance(out, Message):
        head = (f"[message p{out.priority} hold={out.hold_seconds:g} key={out.key} "
                f"anim={out.animation} frames={len(out.frames)}]")
        return [head + "\n" + to_ascii(out.grid)]
    grid, _ = to_grid(out)
    return [to_ascii(grid)]


CLOCK = re.compile(r"\b\d{1,2}:\d{2} ?[AP]M?\b")      # wall-clock times in tests that use the real clock


def install(monkeypatch, sink: list, module=None) -> None:
    """Wrap every registered plugin's screen-making methods, and the test module's own
    grid_to_text / to_ascii, so every screen the test produces or looks at lands in `sink`."""
    for name in ("grid_to_text", "to_ascii"):
        fn = getattr(module, name, None)
        if callable(fn):
            def look(grid, *a, _fn=fn, _name=name, **kw):
                out = _fn(grid, *a, **kw)
                if isinstance(grid, list) and grid and isinstance(grid[0], list):
                    sink.append(f"{_name}: {out}")
                return out
            monkeypatch.setattr(module, name, look)
    from vbhub.plugins import REGISTRY
    from vbhub.plugins.base import Plugin

    def wrap(fn, label):
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def a(self, *args, **kw):
                out = await fn(self, *args, **kw)
                sink.extend(f"{self.name}.{label}: {d}" for d in describe(out))
                return out
            return a

        @functools.wraps(fn)
        def s(self, *args, **kw):
            out = fn(self, *args, **kw)
            sink.extend(f"{self.name}.{label}: {d}" for d in describe(out))
            return out
        return s

    seen = set()
    for cls in REGISTRY.values():
        for klass in cls.__mro__:
            if klass is Plugin or klass is object or klass in seen:
                continue
            seen.add(klass)
            for label in ("build", "watch", "handle_event"):
                if label in klass.__dict__:
                    monkeypatch.setattr(klass, label, wrap(klass.__dict__[label], label))
    random.seed(0)

    class Seeded(random.Random):                   # unseeded Random() picks the same way every run
        def __init__(self, x=None):
            super().__init__(0 if x is None else x)
    monkeypatch.setattr(random, "Random", Seeded)


def finish(nodeid: str, sink: list) -> None:
    sink = [CLOCK.sub("<time>", x) for x in sink]
    if MODE == "record":
        saved()[nodeid] = sink
        FILE.parent.mkdir(exist_ok=True)
        FILE.write_text(json.dumps(saved(), indent=1, sort_keys=True))
    elif MODE == "check" and nodeid in saved():
        want = saved()[nodeid]
        if sink != want:
            import difflib
            diff = "\n".join(difflib.unified_diff("\n".join(want).splitlines(), "\n".join(sink).splitlines(),
                                                  "recorded", "now", lineterm="", n=2))
            raise AssertionError(f"screens changed in {nodeid}:\n{diff}")
