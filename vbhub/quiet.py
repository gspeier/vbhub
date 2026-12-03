"""Quiet hours: the flaps are audible, so the board stays still at night.

During quiet hours a message is written only if it:
  - has priority >= VBHUB_QUIET_MIN_PRIORITY (default 100, i.e. urgent), or
  - comes from a source listed in VBHUB_QUIET_ALLOW (prefix match; default cli,web,plugin:nfl), or
  - is the "settle" screen the rotator puts up as quiet hours begin.
Everything else waits (and expires if it has a TTL).

VBHUB_QUIET_HOURS=22:00-07:00   (blank disables)
VBHUB_QUIET_SETTLE=calendar     calendar | blank | none | text:GOOD NIGHT
"""
from __future__ import annotations

import datetime as dt
import os
import time

from .config import Settings


def _parse_window(s: str | None) -> tuple[dt.time, dt.time] | None:
    if not s or "-" not in s:
        return None
    a, b = (x.strip() for x in s.split("-", 1))
    return dt.time.fromisoformat(a), dt.time.fromisoformat(b)


class QuietHours:
    def __init__(self, window: tuple[dt.time, dt.time] | None, tz, min_priority: int = 100,
                 allow: tuple[str, ...] = ("cli", "web", "plugin:nfl"), settle: str = "calendar"):
        self.window = window
        self.tz = tz
        self.min_priority = min_priority
        self.allow = allow
        self.settle = settle
        self.override: bool | None = None   # True = force quiet, False = skip quiet
        self.override_until: float = 0.0

    @classmethod
    def from_settings(cls, s: Settings) -> "QuietHours":
        allow = tuple(a.strip() for a in str(s.opt("quiet_allow", "cli,web,plugin:nfl")).split(",") if a.strip())
        raw = os.environ.get("VBHUB_QUIET_HOURS")          # set-but-blank means "off"
        return cls(_parse_window("22:00-07:00" if raw is None else raw), s.zone,
                   int(s.opt("quiet_min_priority", 100)), allow, str(s.opt("quiet_settle", "calendar")))

    def _in_window(self, local: dt.datetime) -> bool:
        if not self.window:
            return False
        start, end = self.window
        t = local.time()
        return start <= t < end if start < end else (t >= start or t < end)

    def _now(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    def next_change(self, now: dt.datetime | None = None) -> dt.datetime | None:
        if not self.window:
            return None
        now = now or self._now()
        candidates = []
        for t in self.window:
            c = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
            if c <= now:
                c += dt.timedelta(days=1)
            candidates.append(c)
        return min(candidates)

    def active(self, now: dt.datetime | None = None) -> bool:
        now = now or self._now()
        if self.override is not None and time.time() < self.override_until:
            return self.override
        return self._in_window(now)

    def set_override(self, state: bool | None) -> None:
        """True: quiet now until the next scheduled boundary. False: skip quiet until then. None: back to schedule."""
        if state is None:
            self.override, self.override_until = None, 0.0
            return
        nxt = self.next_change()
        self.override = state
        self.override_until = nxt.timestamp() if nxt else time.time() + 8 * 3600

    def allows(self, msg) -> bool:
        return (getattr(msg, "bypass_quiet", False) or msg.priority >= self.min_priority
                or any(msg.source.startswith(p) for p in self.allow))

    def status(self) -> dict:
        nxt = self.next_change()
        return {
            "enabled": bool(self.window),
            "window": f"{self.window[0]:%H:%M}-{self.window[1]:%H:%M}" if self.window else None,
            "active": self.active(),
            "override": self.override if time.time() < self.override_until else None,
            "next_change": nxt.isoformat() if nxt else None,
            "allow": list(self.allow), "min_priority": self.min_priority,
        }
