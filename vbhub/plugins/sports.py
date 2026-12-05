"""What the sports sources share: one game record, ESPN's scoreboard format, the score rows, and the
live-game rhythm (check often during a game, rarely otherwise; celebrate each final once).

The sources themselves (nfl, mlb, teams, playoffs) keep what's particular to each sport: downs and
the red zone, bases and outs, series, tables.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from ..fmt import clock, parse_time
from ..render import lr
from .base import Plugin

SITE = "https://site.api.espn.com/apis/site/v2/sports/"        # ESPN's public (unofficial) API


@dataclass
class Game:
    """One game from our team's side."""
    id: str
    start: dt.datetime
    state: str              # pre | in | post
    us: str                 # abbreviations
    us_name: str
    us_score: int
    opp: str
    opp_name: str
    opp_score: int
    home: bool
    won: bool | None        # what the feed says, when it says
    broadcast: str = ""

    draw = "T"              # a finished tie; soccer says D

    @property
    def vs(self) -> str:
        return "VS" if self.home else "@"

    @property
    def result(self) -> str:
        if self.won is True:
            return "W"
        if self.us_score == self.opp_score:
            return self.draw if self.state == "post" else "T"
        if self.won is False:
            return "L"
        return "W" if self.us_score > self.opp_score else "L"


# ------------------------------------------------------------------ ESPN ----
def score(c: dict) -> int:
    """A competitor's score, which ESPN gives as "24", 24 or {"displayValue": "24"}."""
    s = c.get("score")
    if isinstance(s, dict):
        s = s.get("displayValue", s.get("value"))
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def is_team(c: dict, key: str) -> bool:
    """Whether an ESPN competitor is the team we follow, by abbreviation or ESPN id."""
    t = c.get("team") or {}
    return key.upper() in (str(t.get("abbreviation", "")).upper(), str(t.get("id", "")), str(c.get("id", "")))


def team_name(c: dict) -> str:
    t = c.get("team") or {}
    return str(t.get("shortDisplayName") or t.get("name") or t.get("abbreviation") or "").upper()


def broadcast(comp: dict) -> str:
    for b in comp.get("broadcasts") or []:
        name = (b.get("names") or [""])[0] or (b.get("media") or {}).get("shortName") or ""
        if name:
            return str(name).upper()
    return ""


def espn_game(ev: dict, key: str) -> tuple[dict, dict] | None:
    """An ESPN event as Game fields from `key`'s side, plus the raw competition (for each sport's
    extras), or None if the team isn't in it."""
    comp = (ev.get("competitions") or [{}])[0]
    cs = comp.get("competitors") or []
    me = next((c for c in cs if is_team(c, key)), None)
    other = next((c for c in cs if c is not me), None)
    when = ev.get("date") or comp.get("date")
    if not me or not other or not when:
        return None
    st = ((comp.get("status") or ev.get("status") or {}).get("type") or {})
    fields = {"id": str(ev.get("id") or comp.get("id")), "start": parse_time(when),
              "state": str(st.get("state") or "pre"),
              "us": str((me.get("team") or {}).get("abbreviation", key)).upper(), "us_name": team_name(me),
              "us_score": score(me), "opp": str((other.get("team") or {}).get("abbreviation", "")).upper(),
              "opp_name": team_name(other), "opp_score": score(other), "home": me.get("homeAway") == "home",
              "won": me.get("winner") if isinstance(me.get("winner"), bool) else None,
              "broadcast": broadcast(comp)}
    return fields, comp


# --------------------------------------------------------------- screens ----
def score_rows(g: Game, color: str, ball: str | None = None) -> list[str]:
    """Two rows, away team on top: our name on a tile in our color, theirs on white, scores at the
    right. With `ball` ("us", "opp" or "" for nobody), a yellow tile after the score shows who has it."""
    def row(name, pts, tile, has):
        return lr(f"{{{tile}}} {name}", str(pts) if ball is None else f"{pts} " + ("{yellow}" if has else " "))
    us = row(g.us_name, g.us_score, color, ball == "us")
    them = row(g.opp_name, g.opp_score, "white", ball == "opp")
    return [them, us] if g.home else [us, them]


def when(t: dt.datetime, tz) -> str:
    """SUN 3:25P, in local time."""
    local = t.astimezone(tz)
    return f"{local:%a} {clock(local)}".upper()


# ----------------------------------------------------------------- plugin ----
class SportsPlugin(Plugin):
    """Checks every `interval` seconds normally and faster around games (set `self._sleep`)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._sleep = self.interval

    def next_sleep(self) -> float:
        return self._sleep

    def last_score(self, key: str, g: Game, state: str | None = None) -> dict | None:
        """The score the last time we looked at this game (None the first time), and remember this one."""
        prev = self.kv(key)
        now = {"us": g.us_score, "opp": g.opp_score}
        self.kv_set(key, {"state": state, **now} if state else now)
        return prev

    def once(self, key: str) -> bool:
        """True the first time it's asked about `key` (a final, a moment), False after."""
        if self.kv(key):
            return False
        self.kv_set(key, True)
        return True
