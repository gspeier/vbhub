"""MLB (defaults to the Yankees): countdown, game day, live score with bases/outs/count,
scoring and home-run effects, win celebration, AL East standings, and division scores.

Data: MLB's Stats API (statsapi.mlb.com). Public and widely used, but not officially supported.

Baseball has 162 games, so live behavior is a setting:
  VBHUB_MLB_LIVE=rotate  (default) the live scoreboard joins the rotation; runs/HRs/wins still cut in
  VBHUB_MLB_LIVE=hold    the scoreboard holds the board for the whole game (like the Eagles)
  VBHUB_MLB_LIVE=off     no live scoreboard; finals and standings only
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from .. import effects
from ..fmt import clock as fmt_time, parse_time
from ..options import Opt
from ..render import countdown_grid, lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

BASE = "https://statsapi.mlb.com/api/v1"
log = logging.getLogger("vbhub.mlb")
REAL_GAMES = {"R", "F", "D", "L", "W", "C", "P"}   # regular season + postseason rounds


@dataclass
class MGame:
    id: str
    start: dt.datetime
    state: str              # pre | in | post
    detailed: str
    game_type: str
    us: str
    us_name: str
    us_score: int
    opp: str
    opp_name: str
    opp_score: int
    home: bool
    inning: int
    half: str               # Top | Middle | Bottom | End
    outs: int
    balls: int
    strikes: int
    on_first: bool
    on_second: bool
    on_third: bool
    us_winner: bool | None

    @property
    def vs(self) -> str:
        return "VS" if self.home else "@"

    @property
    def postponed(self) -> bool:
        d = self.detailed.lower()
        return "postponed" in d or "cancelled" in d or "suspended" in d

    @property
    def result(self) -> str:
        if self.us_winner is True or (self.us_winner is None and self.us_score > self.opp_score):
            return "W"
        return "T" if self.us_score == self.opp_score else "L"


def _side(t: dict) -> tuple[str, str, int, bool | None, str]:
    team = t.get("team") or {}
    return (str(team.get("abbreviation") or "").upper(),
            str(team.get("teamName") or team.get("clubName") or team.get("name") or "").upper(),
            int(t.get("score") or 0), t.get("isWinner") if isinstance(t.get("isWinner"), bool) else None,
            str(team.get("id") or ""))


def parse_mlb_game(g: dict, team: str) -> MGame | None:
    teams = g.get("teams") or {}
    away, home = teams.get("away") or {}, teams.get("home") or {}
    a, h = _side(away), _side(home)
    if a[0] == team.upper():
        me, other, is_home = a, h, False
    elif h[0] == team.upper():
        me, other, is_home = h, a, True
    else:
        return None
    st = g.get("status") or {}
    abstract = str(st.get("abstractGameState") or "Preview")
    state = {"Preview": "pre", "Live": "in", "Final": "post"}.get(abstract, "pre")
    ls = g.get("linescore") or {}
    off = ls.get("offense") or {}
    return MGame(
        id=str(g.get("gamePk")), start=parse_time(g["gameDate"]), state=state,
        detailed=str(st.get("detailedState") or ""), game_type=str(g.get("gameType") or "R"),
        us=me[0], us_name=me[1], us_score=me[2], opp=other[0], opp_name=other[1], opp_score=other[2],
        home=is_home, inning=int(ls.get("currentInning") or 0), half=str(ls.get("inningState") or ""),
        outs=int(ls.get("outs") or 0), balls=int(ls.get("balls") or 0), strikes=int(ls.get("strikes") or 0),
        on_first="first" in off, on_second="second" in off, on_third="third" in off, us_winner=me[3],
    )


def _rows(g: MGame, color: str) -> tuple[str, str]:
    us = lr(f"{{{color}}} {g.us_name}", f"{g.us_score}")
    opp = lr(f"{{white}} {g.opp_name}", f"{g.opp_score}")
    return (opp, us) if g.home else (us, opp)


def live_grid(g: MGame, color: str = "blue"):
    away, home = _rows(g, color)
    half = {"Top": "TOP", "Bottom": "BOT", "Middle": "MID", "End": "END"}.get(g.half, g.half.upper()[:3])
    inning = f"{half} {g.inning}"
    if g.half in ("Top", "Bottom"):
        base = lambda on: "{yellow}" if on else "{white}"
        outs = min(g.outs, 3)
        row3 = lr(inning, f" {base(g.on_second)} ")           # second base on top...
        row4 = lr("OUTS " + "{red}" * outs + "{white}" * (3 - outs),
                  f"{base(g.on_third)} {base(g.on_first)}")    # ...third and first below it
        row5 = f"COUNT {g.balls}-{g.strikes}"
    else:
        row3, row4, row5 = inning, "", ""
    return render_lines([away, home, "", row3, row4, row5], align="left").grid


def final_grid(g: MGame, color: str = "blue"):
    away, home = _rows(g, color)
    head = f"FINAL/{g.inning}" if g.inning > 9 else "FINAL"
    if g.result == "W":
        return render_lines([head, away, home, "", f"{g.us_name} WIN!", effects.stripe(color, "white")]).grid
    return render_lines([head, away, home, "", "", ""]).grid


def gameday_grid(g: MGame, now: dt.datetime, tz, color: str = "blue"):
    local = g.start.astimezone(tz)
    mins = (g.start - now).total_seconds() / 60
    until = f"IN {int(mins // 60)}H {int(mins % 60)}M" if mins > 60 else f"IN {int(mins)} MIN" if mins > 1 else "PLAY BALL!"
    return render_lines([effects.stripe(color, "white"), "GAME DAY", f"{g.us_name} {g.vs} {g.opp_name}",
                         f"FIRST PITCH {fmt_time(local)}", until, effects.stripe(color, "white", 1)]).grid


class MLBPlugin(Plugin):
    name = "mlb"
    title = "Yankees"
    about = "MLB (MLB Stats API). Defaults follow the Yankees."
    options = [
        Opt("mlb_team", "NYY", "Team abbreviation"),
        Opt("mlb_team_id", "147", "MLB's id for the team"),
        Opt("mlb_rivals", ["BAL", "BOS", "TB", "TOR"], "The rest of the division"),
        Opt("mlb_league_id", "103", ""),
        Opt("mlb_division_id", 201, ""),
        Opt("mlb_label", "AL EAST", ""),
        Opt("mlb_color", "blue", "Tile color"),
        Opt("mlb_win_call", "THEEEE YANKEES WIN!", "The win celebration"),
        Opt("mlb_live", "rotate", "rotate: the live score joins the rotation and big moments interrupt; hold: "
            "it holds the board for the whole game; off: finals and standings only",
            choices=("rotate", "hold", "off")),
        Opt("mlb_live_interval", 30.0, "Seconds between live-score checks", low=10),
        Opt("mlb_frame_gap", 8.0, "Seconds between effect frames", low=0, advanced=True),
    ]
    default_interval = 900

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.team = self.get("mlb_team").upper()
        self.team_id = self.get("mlb_team_id")
        self.rivals = [r.upper() for r in self.get("mlb_rivals")]
        self.league_id = self.get("mlb_league_id")
        self.division_id = self.get("mlb_division_id")
        self.label = self.get("mlb_label").upper()
        self.color = self.get("mlb_color").lower()
        self.win_call = self.get("mlb_win_call").upper()
        self.live_mode = self.get("mlb_live")
        self.live_interval = self.get("mlb_live_interval")
        self.frame_gap = self.get("mlb_frame_gap")
        self._sleep = self.interval

    def next_sleep(self) -> float:
        return self._sleep

    async def _get(self, path: str, params: dict | None = None, ttl: float = 0):
        return await self.fetch_json(BASE + path, params, ttl)

    # -- data --
    async def _games(self, now: dt.datetime, ttl: float = 900) -> list[MGame]:
        utc = now.astimezone(dt.timezone.utc)                # the schedule's dates are in UTC
        start = (utc - dt.timedelta(days=1)).date().isoformat()
        end = (utc + dt.timedelta(days=200)).date().isoformat()
        data = await self._get("/schedule", {"sportId": 1, "teamId": self.team_id, "startDate": start,
                                             "endDate": end, "hydrate": "linescore,team"}, ttl=ttl)
        out = []
        for d in data.get("dates") or []:
            for g in d.get("games") or []:
                if str(g.get("gameType") or "R") in REAL_GAMES:
                    mg = parse_mlb_game(g, self.team)
                    if mg:
                        out.append(mg)
        return sorted(out, key=lambda g: g.start)

    def _focus(self, games: list[MGame], now: dt.datetime) -> MGame | None:
        tz = self.settings.zone
        today = now.astimezone(tz).date()
        live = [g for g in games if g.state == "in"]
        if live:
            return live[0]
        todays = [g for g in games if g.start.astimezone(tz).date() == today]
        for g in todays:   # a fresh final we haven't celebrated
            if g.state == "post" and not g.postponed and not self.kv(f"final:{g.id}"):
                return g
        for g in todays:
            if g.state == "pre" and not g.postponed:
                return g
        for g in games:    # late west-coast finals after midnight
            if g.state == "post" and not self.kv(f"final:{g.id}") and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=8):
                return g
        return None

    async def _scoring_play(self, game_id: str) -> tuple[str, str]:
        """(event type, batter last name) of the latest scoring play, best effort."""
        try:
            pbp = await self._get(f"/game/{game_id}/playByPlay", ttl=0)
            plays, scoring = pbp.get("allPlays") or [], pbp.get("scoringPlays") or []
            if scoring:
                play = plays[scoring[-1]]
                res = play.get("result") or {}
                batter = ((play.get("matchup") or {}).get("batter") or {}).get("fullName", "")
                kind = "grand_slam" if res.get("eventType") == "home_run" and int(res.get("rbi") or 0) == 4 else str(res.get("eventType") or "")
                return kind, batter.split()[-1].upper() if batter else ""
        except Exception as e:  # noqa: BLE001
            log.debug("play-by-play failed: %s", e)
        return "", ""

    # -- for the morning summary --
    async def headline(self) -> tuple[str, int | None, str] | None:
        now = self.now()
        tz = self.settings.zone
        games = await self._games(now)
        for g in games:
            if g.postponed:
                continue
            if g.state == "post" and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=20):
                return ("result", None, f"{g.us_name} {'WON' if g.result == 'W' else 'LOST'} {g.us_score}-{g.opp_score}")
        for g in games:
            if g.state == "pre" and g.start.astimezone(tz).date() == now.astimezone(tz).date() and not g.postponed:
                return ("today", None, f"{g.us_name} {g.vs} {g.opp} {fmt_time(g.start.astimezone(tz))}")
        return None

    # -- watch --
    async def watch(self):
        now = self.now()
        games = await self._games(now, ttl=0 if self._sleep <= 60 else 900)
        g = self._focus(games, now)
        if not g:
            self._sleep = self.interval
            return None
        if g.state == "in":
            self._sleep = self.live_interval
            return await self._live(g)
        if g.state == "post":
            self._sleep = self.interval
            return self._final(g)
        mins = (g.start - now).total_seconds() / 60
        self._sleep = 60 if mins <= 30 else 600
        if self.kv(f"game:{g.id}") is None:
            self.kv_set(f"game:{g.id}", {"us": 0, "opp": 0})
        return None

    async def _live(self, g: MGame) -> Message | None:
        if self.live_mode == "off":
            return None
        prev = self.kv(f"game:{g.id}") or {"us": g.us_score, "opp": g.opp_score}
        self.kv_set(f"game:{g.id}", {"us": g.us_score, "opp": g.opp_score})
        frames, anim = [], None
        if g.us_score > int(prev.get("us", 0)):
            kind, batter = await self._scoring_play(g.id)
            anim = "fireworks" if kind in ("home_run", "grand_slam") else None
            c = self.color
            if kind == "grand_slam":
                frames = [(effects.solid(c), effects.transition("curtain")),
                          (effects.framed(f"GRAND SLAM!\n{batter}!", c, "white"), effects.transition("wave"))]
            elif kind == "home_run":
                frames = [(effects.framed(f"HOME RUN!\n{batter}!".strip("\n!") + "!", c, "white"), effects.transition("wave"))]
            else:
                runs = g.us_score - int(prev.get("us", 0))
                frames = [(effects.framed(f"{g.us_name} SCORE{'' if runs == 1 else ' ' + str(runs)}!", c, "white"),
                           effects.transition("wave"))]
        grid = live_grid(g, self.color)
        if self.live_mode == "hold":
            return Message(grid=grid, priority=95 if frames else 70, hold_seconds=self.live_interval * 4,
                           hold_priority=60, frames=frames, frame_gap=self.frame_gap, ttl_seconds=self.live_interval * 2,
                           animation=anim)
        if frames:   # rotate mode: only the moments interrupt
            return Message(grid=grid, priority=95, hold_seconds=45, hold_priority=20, frames=frames,
                           frame_gap=self.frame_gap, ttl_seconds=120, animation=anim)
        return None

    def _final(self, g: MGame) -> Message | None:
        if g.postponed or self.kv(f"final:{g.id}"):
            return None
        self.kv_set(f"final:{g.id}", True)
        grid = final_grid(g, self.color)
        if g.result == "W":
            c = self.color
            frames = [(effects.solid(c), effects.transition("curtain")),
                      (effects.framed(self.win_call, c, "white"), effects.transition("wave")),
                      (effects.checker(c, "white"), effects.transition("diagonal"))]
            return Message(grid=grid, priority=PRIORITIES["high"], hold_seconds=1800, hold_priority=20,
                           frames=frames, frame_gap=self.frame_gap, animation="confetti")
        return Message(grid=grid, priority=PRIORITIES["normal"], hold_seconds=900, hold_priority=20)

    # -- rotation --
    async def build(self):
        now = self.now()
        games = await self._games(now)
        g = self._focus(games, now)
        if g and g.state == "in" and self.live_mode != "off":
            fresh = await self._games(now, ttl=0)
            g2 = next((x for x in fresh if x.id == g.id), g)
            return live_grid(g2, self.color)
        if g and g.state == "pre":
            return gameday_grid(g, now, self.settings.zone, self.color)
        nxt = next((x for x in games if x.state == "pre" and x.start > now and not x.postponed), None)
        for _ in range(3):
            screen = ("countdown", "standings", "division")[self.next_turn() % 3]
            out = await getattr(self, f"_{screen}")(nxt, now)
            if out is not None:
                return out
        return None

    async def _countdown(self, nxt: MGame | None, now: dt.datetime):
        if not nxt:
            return None
        tz = self.settings.zone
        days = (nxt.start.astimezone(tz).date() - now.astimezone(tz).date()).days
        if days < 2:
            return None   # game-day screen covers today; tomorrow shows in division/standings
        return countdown_grid(f"{nxt.us_name} {nxt.vs}\n{nxt.opp_name}", days, self.color)

    async def _standings(self, nxt: MGame | None, now: dt.datetime):
        season = now.astimezone(self.settings.zone).year
        for yr in (season, season - 1):
            data = await self._get("/standings", {"leagueId": self.league_id, "season": yr,
                                                  "standingsTypes": "regularSeason", "hydrate": "team"}, ttl=3600)
            for rec in data.get("records") or []:
                if int((rec.get("division") or {}).get("id") or 0) != self.division_id:
                    continue
                teams = rec.get("teamRecords") or []
                if not teams or all(int(t.get("wins") or 0) + int(t.get("losses") or 0) == 0 for t in teams):
                    break
                head = self.label if yr == season else f"{self.label} {yr}"
                lines = [lr(f"{{{self.color}}} {head}", "W-L  GB")]
                for t in sorted(teams, key=lambda t: int(t.get("divisionRank") or 99))[:5]:
                    team = t.get("team") or {}
                    name = str(team.get("teamName") or team.get("name") or "").upper()[:10]
                    gb = str(t.get("gamesBack") or "-")
                    lines.append(lr(name, f"{t.get('wins')}-{t.get('losses')} {gb:>4}"))
                return render_lines(lines, align="left").grid
        return None

    async def _division(self, nxt: MGame | None, now: dt.datetime):
        tz = self.settings.zone
        day = now.astimezone(tz).date()
        data = await self._get("/schedule", {"sportId": 1, "date": day.isoformat(), "hydrate": "linescore,team"}, ttl=300)
        found: dict[str, MGame] = {}
        for d in data.get("dates") or []:
            for g in d.get("games") or []:
                for abbr in [self.team] + self.rivals:
                    mg = parse_mlb_game(g, abbr)
                    if mg and abbr not in found:
                        found[abbr] = mg
        if not found:
            return None
        lines: list = [f"{{{self.color}}} {self.label} TODAY"]
        for abbr in [self.team] + self.rivals:
            g = found.get(abbr)
            if not g:
                lines.append(lr(abbr, "OFF"))
            elif g.postponed:
                lines.append(lr(g.us_name[:10], "PPD"))
            elif g.state == "post":
                lines.append(lr(g.us_name[:10], f"{g.result} {g.us_score}-{g.opp_score} {g.opp}"))
            elif g.state == "in":
                half = "T" if g.half == "Top" else "B" if g.half == "Bottom" else "M"
                lines.append(lr(g.us_name[:10], f"{g.us_score}-{g.opp_score} {half}{g.inning}"))
            else:
                lines.append(lr(g.us_name[:10], f"{fmt_time(g.start.astimezone(tz))} {g.vs} {g.opp}"))
        return render_lines(lines, align="left").grid
