"""NFL: countdown to the next game, game-day takeover, live scores with celebration
effects, and a division watch (standings + this week's results for every rival).

Data: ESPN's public site API (unofficial and undocumented; widely used by hobby
projects, but it can change without notice).

What shows when:
  live game         scoreboard every 30s, holds the board; TD / FG / 2-pt effects; kickoff effect
  final             win: celebration sequence, held 1h; loss: final score, held 30 min
  game day (pre)    GAME DAY screen with kickoff time and network; checkerboard effect the
                    first time each game day; takes over the board in the last 15 minutes
  other days        rotates: countdown to next game, division standings, rival watch
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass

from .. import effects
from ..fmt import clock
from ..options import Opt
from ..render import countdown_grid, lr, render_lines
from ..scheduler import PRIORITIES, Message
from .sports import SITE, Game, SportsPlugin, espn_game, is_team, score_rows, when

BASE = SITE + "football/nfl"
log = logging.getLogger("vbhub.nfl")

LIVE_PRIORITY = 70        # above rotation and game-day screens, below manual messages
LIVE_HOLD_FLOOR = 60      # while a live screen is held, only priority >= 60 can cut in
EFFECT_PRIORITY = 95


# ---------------------------------------------------------------- parsing ----
@dataclass
class NFLGame(Game):
    description: str = ""   # "In Progress", "Halftime", "End of Period", "Final", ...
    period: int = 0
    clock: str = ""
    down_text: str = ""
    red_zone: bool = False
    possession: str = ""    # "us" | "opp" | "" (nobody, or not known)


def parse_game(event: dict, team: str) -> NFLGame | None:
    got = espn_game(event, team)
    if not got:
        return None
    fields, comp = got
    status = comp.get("status") or event.get("status") or {}
    sit = comp.get("situation") or {}
    poss = str(sit.get("possession") or "")
    ball = ""
    for c in comp.get("competitors") or []:
        if poss and poss == str((c.get("team") or {}).get("id") or c.get("id") or ""):
            ball = "us" if is_team(c, team) else "opp"
    return NFLGame(**fields, description=str((status.get("type") or {}).get("description") or ""),
                   period=int(status.get("period") or 0), clock=str(status.get("displayClock") or ""),
                   down_text=str(sit.get("downDistanceText") or ""), red_zone=bool(sit.get("isRedZone")),
                   possession=ball)


def win_pct(rec: str) -> float:
    nums = [int(n) for n in re.findall(r"\d+", rec or "")][:3]
    if not nums:
        return 0.0
    w, l, t = (nums + [0, 0, 0])[:3]
    games = w + l + t
    return (w + 0.5 * t) / games if games else 0.0


# ---------------------------------------------------------------- screens ----
def live_grid(g: NFLGame, color: str = "green", show_clock: bool = True):
    away, home = score_rows(g, color, ball=g.possession)
    desc = g.description.upper()
    if "HALF" in desc:
        status = "HALFTIME"
    elif "END" in desc:
        status = f"END OF Q{g.period}" if g.period <= 4 else "END OF OT"
    elif g.period > 4:
        status = f"OT {g.clock}" if show_clock else "OT"
    else:
        status = f"Q{g.period} {g.clock}" if show_clock else f"Q{g.period}"
    if g.red_zone:
        extra = "{red}{red}{red} RED ZONE {red}{red}{red}"
    else:
        extra = f"ON {g.broadcast}" if g.broadcast else ""
    return render_lines([away, home, "", status, g.down_text.upper(), extra]).grid


def final_grid(g: NFLGame, color: str = "green", chant: str = "GO BIRDS!"):
    away, home = score_rows(g, color, ball="")
    head = "FINAL/OT" if g.period > 4 else "FINAL"
    if g.result == "W":
        return render_lines([head, away, home, "", f"{g.us_name} WIN! {chant}", effects.stripe(color, "white")]).grid
    return render_lines([head, away, home, "", "TIE GAME" if g.result == "T" else "", ""]).grid


def gameday_grid(g: NFLGame, now: dt.datetime, tz, color: str = "green"):
    local = g.start.astimezone(tz)
    mins = (g.start - now).total_seconds() / 60
    if mins > 60:
        until = f"IN {int(mins // 60)}H {int(mins % 60)}M"
    elif mins > 1:
        until = f"IN {int(mins)} MIN"
    else:
        until = "ANY MINUTE NOW"
    kick = f"KICKOFF {clock(local)} {g.broadcast}".strip()
    return render_lines([effects.stripe(color, "white"), "GAME DAY!", f"{g.us_name} {g.vs} {g.opp_name}",
                         kick, until, effects.stripe(color, "white", 1)]).grid


# ----------------------------------------------------------------- plugin ----
class NFLPlugin(SportsPlugin):
    name = "nfl"
    title = "Eagles"
    about = "NFL (ESPN data). Defaults follow the Eagles."
    options = [
        Opt("nfl_team", "PHI", "Team abbreviation"),
        Opt("nfl_rivals", ["DAL", "NYG", "WSH"], "The rest of the division"),
        Opt("nfl_label", "NFC EAST", ""),
        Opt("nfl_color", "green", "Tile color"),
        Opt("nfl_chant", "GO BIRDS!", "The win celebration"),
        Opt("nfl_live_interval", 30.0, "Seconds between live-score checks", low=10),
        Opt("nfl_frame_gap", 8.0, "Seconds between effect frames", low=0),
        Opt("nfl_show_clock", True, "Show the game clock on the live score"),
    ]
    default_interval = 900   # watch cadence on non-game days; speeds up automatically

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.team = self.get("nfl_team").upper()
        self.rivals = [r.upper() for r in self.get("nfl_rivals")]
        self.label = self.get("nfl_label").upper()
        self.color = self.get("nfl_color").lower()
        self.chant = self.get("nfl_chant").upper()
        self.live_interval = self.get("nfl_live_interval")
        self.frame_gap = self.get("nfl_frame_gap")
        self.show_clock = self.get("nfl_show_clock")

    # -- plumbing (tests override _get and now) --
    async def _get(self, path: str, params: dict | None = None, ttl: float = 0):
        return await self.fetch_json(BASE + path, params, ttl)

    # -- data --
    async def _games(self) -> list[NFLGame]:
        games: dict[str, NFLGame] = {}
        for season_type in (2, 3):  # regular season, postseason
            try:
                data = await self._get(f"/teams/{self.team.lower()}/schedule", {"seasontype": season_type}, ttl=3600)
            except Exception as e:  # noqa: BLE001
                log.debug("schedule seasontype=%s failed: %s", season_type, e)
                continue
            for ev in data.get("events") or []:
                g = parse_game(ev, self.team)
                if g:
                    games[g.id] = g
        return sorted(games.values(), key=lambda g: g.start)

    def _focus(self, games: list[NFLGame], now: dt.datetime) -> NFLGame | None:
        tz = self.settings.zone
        today = now.astimezone(tz).date()
        for g in games:
            if g.state == "in":
                return g
        for g in games:
            if g.start.astimezone(tz).date() == today:
                return g
            if g.state == "post" and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=12):
                return g
        return None

    async def _refresh(self, g: NFLGame) -> NFLGame:
        """Live details (clock, possession, down & distance) come from the scoreboard."""
        try:
            data = await self._get("/scoreboard", ttl=0 if g.state == "in" else 60)
        except Exception as e:  # noqa: BLE001
            log.warning("scoreboard fetch failed: %s", e)
            return g
        for ev in data.get("events") or []:
            if str(ev.get("id")) == g.id:
                return parse_game(ev, self.team) or g
        return g

    # -- for the morning summary --
    async def headline(self) -> tuple[str, int | None, str] | None:
        """('today'|'result'|'live', None, text) or ('next', days, label)."""
        now = self.now()
        tz = self.settings.zone
        games = await self._games()
        for g in games:
            local = g.start.astimezone(tz)
            if g.state == "in":
                return ("live", None, f"{g.us_name} {g.us_score}-{g.opp_score} Q{g.period}")
            if g.state == "post" and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=20):
                return ("result", None, f"{g.us_name} {'WON' if g.result == 'W' else 'LOST' if g.result == 'L' else 'TIED'} {g.us_score}-{g.opp_score}")
            if g.state == "pre" and local.date() == now.astimezone(tz).date():
                return ("today", None, f"{g.us_name} {g.vs} {g.opp} {clock(local)}")
        nxt = next((x for x in games if x.state == "pre" and x.start > now), None)
        if nxt:
            days = (nxt.start.astimezone(tz).date() - now.astimezone(tz).date()).days
            return ("next", days, f"{nxt.us_name} {nxt.vs} {nxt.opp}", when(nxt.start, tz))
        return None

    # -- watch: things that can't wait --
    async def watch(self):
        now = self.now()
        games = await self._games()
        g = self._focus(games, now)
        if not g:
            self._sleep = self.interval
            return None
        g = await self._refresh(g)
        if g.state == "in":
            self._sleep = self.live_interval
            return self._live(g)
        if g.state == "post":
            self._sleep = self.interval
            return self._final(g)
        mins = (g.start - now).total_seconds() / 60
        self._sleep = 60 if mins <= 90 else 300
        return self._gameday_alert(g, now, mins)

    # -- build: rotation screens --
    async def build(self):
        now = self.now()
        games = await self._games()
        g = self._focus(games, now)
        if g and g.state == "pre":
            return gameday_grid(g, now, self.settings.zone, self.color)
        if g and g.state == "in":
            return live_grid(await self._refresh(g), self.color, self.show_clock)
        nxt = next((x for x in games if x.state == "pre" and x.start > now), None)
        for _ in range(3):
            screen = ("countdown", "standings", "rivals")[self.next_turn() % 3]
            out = await getattr(self, f"_{screen}")(nxt, now)
            if out is not None:
                return out
        return None

    def _score_frames(self, gained: int, name: str) -> list:
        c, T = self.color, effects.transition
        if gained >= 6:
            return [(effects.solid(c), T("curtain")), (effects.framed(f"TOUCHDOWN!\n{name}!", c, "white"), T("wave"))]
        if gained == 3:
            return [(effects.framed("FIELD GOAL!\nIT'S GOOD!", c, "white"), T("wave"))]
        if gained == 2:
            return [(effects.framed(f"2 POINTS!\n{self.chant}", c, "white"), T("wave"))]
        return []  # extra point: just update the score

    def _live(self, g: NFLGame) -> Message:
        prev = self.last_score(f"game:{g.id}", g, "in")
        frames: list = []
        anim = None
        if (prev is None and g.us_score + g.opp_score == 0 and g.period <= 1) or (prev and prev.get("state") == "pre"):
            frames = [(effects.framed(f"KICKOFF!\n{self.chant}", self.color, "white"), effects.transition("curtain"))]
            anim = "slot_machine"
        elif prev:
            gained = g.us_score - int(prev.get("us", 0))
            frames = self._score_frames(gained, g.us_name)
            anim = "fireworks" if gained >= 6 else None
        return Message(grid=live_grid(g, self.color, self.show_clock),
                       priority=EFFECT_PRIORITY if frames else LIVE_PRIORITY,
                       hold_seconds=self.live_interval * 4, hold_priority=LIVE_HOLD_FLOOR,
                       ttl_seconds=self.live_interval * 2, frames=frames, frame_gap=self.frame_gap,
                       animation=anim)

    def _final(self, g: NFLGame) -> Message | None:
        if not self.once(f"final:{g.id}"):
            return None  # already shown; fall back to the rotation (standings now include it)
        self.last_score(f"game:{g.id}", g, "post")
        grid = final_grid(g, self.color, self.chant)
        if g.result == "W":
            spelled = "-".join(g.us_name.replace(" ", ""))
            frames = [
                (effects.solid(self.color), effects.transition("curtain")),
                (effects.framed(f"{spelled}\n{g.us_name}!", self.color, "white"), effects.transition("wave")),
                (effects.checker(self.color, "white"), effects.transition("diagonal")),
            ]
            return Message(grid=grid, priority=PRIORITIES["high"], hold_seconds=3600, hold_priority=20,
                           frames=frames, frame_gap=self.frame_gap, transition=effects.transition("wave"),
                           animation="confetti")
        return Message(grid=grid, priority=PRIORITIES["normal"], hold_seconds=1800, hold_priority=20)

    def _gameday_alert(self, g: NFLGame, now: dt.datetime, mins: float) -> Message | None:
        if self.kv(f"game:{g.id}") is None:
            self.kv_set(f"game:{g.id}", {"state": "pre", "us": 0, "opp": 0})
        grid = gameday_grid(g, now, self.settings.zone, self.color)
        if mins <= 15:
            return Message(grid=grid, priority=LIVE_PRIORITY, hold_seconds=180, hold_priority=LIVE_HOLD_FLOOR)
        if self.once(f"gameday:{g.id}"):
            return Message(grid=grid, priority=40, frame_gap=self.frame_gap,
                           frames=[(effects.checker(self.color, "white"), effects.transition("diagonal"))],
                           transition=effects.transition("wave"))
        return None  # the rotation shows the game-day screen the rest of the day

    async def _countdown(self, nxt: NFLGame | None, now: dt.datetime):
        if not nxt:
            return None
        tz = self.settings.zone
        local = nxt.start.astimezone(tz)
        days = (local.date() - now.astimezone(tz).date()).days
        footer = f"{local:%a %b} {local.day} {clock(local)}".upper()
        if nxt.broadcast and len(footer) + 1 + len(nxt.broadcast) <= 22:
            footer += " " + nxt.broadcast
        return countdown_grid(f"{nxt.us_name} {nxt.vs} {nxt.opp_name}", days, self.color, footer=footer)

    async def _standings(self, nxt: NFLGame | None, now: dt.datetime):
        rows = []
        for abbr in [self.team] + self.rivals:
            try:
                t = (await self._get(f"/teams/{abbr.lower()}", ttl=3600)).get("team") or {}
            except Exception as e:  # noqa: BLE001
                log.warning("team %s fetch failed: %s", abbr, e)
                continue
            items = (t.get("record") or {}).get("items") or []
            rec = next((i.get("summary") for i in items if i.get("type") == "total"), None) \
                or (items[0].get("summary") if items else "0-0")
            m = re.match(r"(\d+)", str(t.get("standingSummary") or ""))
            rows.append((int(m.group(1)) if m else None, win_pct(rec), str(t.get("shortDisplayName") or abbr).upper(), rec))
        if not rows:
            return None
        if all(r[0] is not None for r in rows):
            rows.sort(key=lambda r: r[0])
        else:
            rows.sort(key=lambda r: -r[1])
        lines = [lr(f"{{{self.color}}} {self.label}", "W-L")]
        for i, (rank, _, name, rec) in enumerate(rows, 1):
            lines.append(lr(f"{rank or i} {name}", rec))
        if nxt:
            lines.append(lr(f"NEXT {nxt.vs} {nxt.opp}", when(nxt.start, self.settings.zone)))
        return render_lines(lines[:6]).grid

    async def _rivals(self, nxt: NFLGame | None, now: dt.datetime):
        try:
            data = await self._get("/scoreboard", ttl=300)
        except Exception as e:  # noqa: BLE001
            log.warning("scoreboard fetch failed: %s", e)
            return None
        found: dict[str, NFLGame] = {}
        for ev in data.get("events") or []:
            for abbr in [self.team] + self.rivals:
                g = parse_game(ev, abbr)
                if g:
                    found[abbr] = g
        if not found:
            return None  # offseason / no games this week
        tz = self.settings.zone
        rows = []   # (name, abbreviation, matchup, time or score): the time or score sits at the far right
        for abbr in [self.team] + self.rivals:
            g = found.get(abbr)
            if not g:
                rows.append((abbr, abbr, "", "BYE"))
                continue
            if g.state == "post":
                right = f"{g.result} {g.us_score}-{g.opp_score}"
            elif g.state == "in":
                right = f"{g.us_score}-{g.opp_score} " + ("HALF" if "HALF" in g.description.upper() else f"Q{g.period}")
            else:
                right = when(g.start, tz)
            rows.append((g.us_name, g.us, f"{g.vs} {g.opp}", right))
        # team names when every row fits, otherwise abbreviations for all
        names_fit = all(len(f"{n} {m}".strip()) + 1 + len(r) <= 22 for n, _, m, r in rows)
        lines: list = [f"{{{self.color}}} THIS WEEK"] + [lr(f"{n if names_fit else a} {m}".strip(), r) for n, a, m, r in rows]
        return render_lines(lines, align="left").grid
