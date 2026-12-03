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

Config (defaults are for the Eagles):
  VBHUB_NFL_TEAM=PHI  VBHUB_NFL_RIVALS=DAL,NYG,WSH  VBHUB_NFL_LABEL=NFC EAST
  VBHUB_NFL_COLOR=green  VBHUB_NFL_CHANT=GO BIRDS!  VBHUB_NFL_LIVE_INTERVAL=30
  VBHUB_NFL_FRAME_GAP=8  VBHUB_NFL_SHOW_CLOCK=true
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass

from .. import effects
from ..render import countdown_grid, lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

BASE = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"
log = logging.getLogger("vbhub.nfl")

LIVE_PRIORITY = 70        # above rotation and game-day screens, below manual messages
LIVE_HOLD_FLOOR = 60      # while a live screen is held, only priority >= 60 can cut in
EFFECT_PRIORITY = 95


# ---------------------------------------------------------------- parsing ----
def parse_time(s: str) -> dt.datetime:
    s = s.strip().replace("Z", "+00:00")
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass
    return dt.datetime.fromisoformat(s)


def _score(c: dict) -> int:
    s = c.get("score")
    if isinstance(s, dict):
        s = s.get("displayValue", s.get("value"))
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _broadcast(comp: dict) -> str:
    for b in comp.get("broadcasts") or []:
        if b.get("names"):
            return str(b["names"][0])
        media = b.get("media") or {}
        if media.get("shortName"):
            return str(media["shortName"])
    return ""


def _team_name(c: dict) -> str:
    t = c.get("team") or {}
    return str(t.get("shortDisplayName") or t.get("name") or t.get("abbreviation") or "").upper()


@dataclass
class Game:
    id: str
    start: dt.datetime
    state: str              # pre | in | post
    description: str        # "In Progress", "Halftime", "End of Period", "Final", ...
    us: str
    us_name: str
    us_score: int
    opp: str
    opp_name: str
    opp_score: int
    home: bool
    period: int
    clock: str
    down_text: str
    red_zone: bool
    possession: str | None  # "us" | "opp" | None
    broadcast: str
    us_winner: bool | None

    @property
    def vs(self) -> str:
        return "VS" if self.home else "@"

    @property
    def result(self) -> str:
        if self.us_winner is True or (self.us_winner is None and self.us_score > self.opp_score):
            return "W"
        if self.us_score == self.opp_score:
            return "T"
        return "L"


def parse_game(event: dict, team: str) -> Game | None:
    comp = (event.get("competitions") or [{}])[0]
    comps = comp.get("competitors") or []
    me = next((c for c in comps if str((c.get("team") or {}).get("abbreviation", "")).upper() == team.upper()), None)
    other = next((c for c in comps if c is not me), None)
    if not me or not other or not event.get("date"):
        return None
    status = comp.get("status") or event.get("status") or {}
    st = status.get("type") or {}
    sit = comp.get("situation") or {}
    poss = str(sit.get("possession") or "")
    my_id = str((me.get("team") or {}).get("id") or me.get("id") or "")
    opp_id = str((other.get("team") or {}).get("id") or other.get("id") or "")
    possession = "us" if poss and poss == my_id else "opp" if poss and poss == opp_id else None
    return Game(
        id=str(event.get("id")), start=parse_time(event["date"]),
        state=str(st.get("state") or "pre"), description=str(st.get("description") or ""),
        us=team.upper(), us_name=_team_name(me), us_score=_score(me),
        opp=str((other.get("team") or {}).get("abbreviation", "")).upper(), opp_name=_team_name(other),
        opp_score=_score(other), home=me.get("homeAway") == "home",
        period=int(status.get("period") or 0), clock=str(status.get("displayClock") or ""),
        down_text=str(sit.get("downDistanceText") or ""), red_zone=bool(sit.get("isRedZone")),
        possession=possession, broadcast=_broadcast(comp),
        us_winner=me.get("winner") if isinstance(me.get("winner"), bool) else None,
    )


def fmt_time(t: dt.datetime) -> str:
    h = t.hour % 12 or 12
    return f"{h}{'' if t.minute == 0 else f':{t.minute:02d}'}{'A' if t.hour < 12 else 'P'}"


def win_pct(rec: str) -> float:
    nums = [int(n) for n in re.findall(r"\d+", rec or "")][:3]
    if not nums:
        return 0.0
    w, l, t = (nums + [0, 0, 0])[:3]
    games = w + l + t
    return (w + 0.5 * t) / games if games else 0.0


# ---------------------------------------------------------------- screens ----
def _team_row(name: str, score: int, tile: str, has_ball: bool) -> str:
    return lr(f"{{{tile}}} {name}", f"{score} " + ("{yellow}" if has_ball else " "))


def _rows(g: Game, color: str, show_ball: bool) -> tuple[str, str]:
    us = _team_row(g.us_name, g.us_score, color, show_ball and g.possession == "us")
    opp = _team_row(g.opp_name, g.opp_score, "white", show_ball and g.possession == "opp")
    return (opp, us) if g.home else (us, opp)   # away team on top


def live_grid(g: Game, color: str = "green", show_clock: bool = True):
    away, home = _rows(g, color, True)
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
        extra = f"ON {g.broadcast.upper()}" if g.broadcast else ""
    return render_lines([away, home, "", status, g.down_text.upper(), extra]).grid


def final_grid(g: Game, color: str = "green", chant: str = "GO BIRDS!"):
    away, home = _rows(g, color, False)
    head = "FINAL/OT" if g.period > 4 else "FINAL"
    if g.result == "W":
        return render_lines([head, away, home, "", f"{g.us_name} WIN! {chant}", effects.stripe(color, "white")]).grid
    return render_lines([head, away, home, "", "TIE GAME" if g.result == "T" else "", ""]).grid


def gameday_grid(g: Game, now: dt.datetime, tz, color: str = "green"):
    local = g.start.astimezone(tz)
    mins = (g.start - now).total_seconds() / 60
    if mins > 60:
        until = f"IN {int(mins // 60)}H {int(mins % 60)}M"
    elif mins > 1:
        until = f"IN {int(mins)} MIN"
    else:
        until = "ANY MINUTE NOW"
    kick = f"KICKOFF {fmt_time(local)} {g.broadcast.upper()}".strip()
    return render_lines([effects.stripe(color, "white"), "GAME DAY!", f"{g.us_name} {g.vs} {g.opp_name}",
                         kick, until, effects.stripe(color, "white", 1)]).grid


# ----------------------------------------------------------------- plugin ----
class NFLPlugin(Plugin):
    name = "nfl"
    default_interval = 900   # watch cadence on non-game days; speeds up automatically

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        o = self.settings.opt
        self.team = str(o("nfl_team", "PHI")).upper()
        self.rivals = [r.strip().upper() for r in str(o("nfl_rivals", "DAL,NYG,WSH")).split(",") if r.strip()]
        self.label = str(o("nfl_label", "NFC EAST")).upper()
        self.color = str(o("nfl_color", "green")).lower()
        self.chant = str(o("nfl_chant", "GO BIRDS!")).upper()
        self.live_interval = float(o("nfl_live_interval", 30))
        self.frame_gap = float(o("nfl_frame_gap", 8))
        self.show_clock = self.settings.opt_bool("nfl_show_clock", True)
        self._sleep = self.interval
        self._i = 0

    # -- plumbing (tests override _get and _now) --
    def next_sleep(self) -> float:
        return self._sleep

    def _now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)

    async def _get(self, path: str, params: dict | None = None, ttl: float = 0):
        return await self.fetch_json(BASE + path, params, ttl)

    def _kv(self, key, default=None):
        return self.store.kv_get(key, default) if self.store else default

    def _kvset(self, key, value):
        if self.store:
            self.store.kv_set(key, value)

    # -- data --
    async def _games(self) -> list[Game]:
        games: dict[str, Game] = {}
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

    def _focus(self, games: list[Game], now: dt.datetime) -> Game | None:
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

    async def _refresh(self, g: Game) -> Game:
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
        now = self._now()
        tz = self.settings.zone
        games = await self._games()
        for g in games:
            local = g.start.astimezone(tz)
            if g.state == "in":
                return ("live", None, f"{g.us_name} {g.us_score}-{g.opp_score} Q{g.period}")
            if g.state == "post" and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=20):
                return ("result", None, f"{g.us_name} {'WON' if g.result == 'W' else 'LOST' if g.result == 'L' else 'TIED'} {g.us_score}-{g.opp_score}")
            if g.state == "pre" and local.date() == now.astimezone(tz).date():
                return ("today", None, f"{g.us_name} {g.vs} {g.opp} {fmt_time(local)}")
        nxt = next((x for x in games if x.state == "pre" and x.start > now), None)
        if nxt:
            days = (nxt.start.astimezone(tz).date() - now.astimezone(tz).date()).days
            local = nxt.start.astimezone(tz)
            return ("next", days, f"{nxt.us_name} {nxt.vs} {nxt.opp}", f"{local:%a} {fmt_time(local)}".upper())
        return None

    # -- watch: things that can't wait --
    async def watch(self):
        now = self._now()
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
        now = self._now()
        games = await self._games()
        g = self._focus(games, now)
        if g and g.state == "pre":
            return gameday_grid(g, now, self.settings.zone, self.color)
        if g and g.state == "in":
            return live_grid(await self._refresh(g), self.color, self.show_clock)
        nxt = next((x for x in games if x.state == "pre" and x.start > now), None)
        for _ in range(3):
            screen = ("countdown", "standings", "rivals")[self._i % 3]
            self._i += 1
            out = await getattr(self, f"_{screen}")(nxt, now)
            if out is not None:
                return out
        return None

    def _score_frames(self, gained: int, name: str) -> list:
        c, T = self.color, effects.transition
        if gained >= 6:
            return [(effects.solid(c), T("curtain")), (effects.framed(f"TOUCHDOWN!\n{name}!", c, "white"), T("wave"))]
        if gained == 3:
            return [(effects.framed(f"FIELD GOAL!\nIT'S GOOD!", c, "white"), T("wave"))]
        if gained == 2:
            return [(effects.framed(f"2 POINTS!\n{self.chant}", c, "white"), T("wave"))]
        return []  # extra point: just update the score

    def _live(self, g: Game) -> Message:
        key = f"nfl:game:{g.id}"
        prev = self._kv(key)
        frames: list = []
        anim = None
        if (prev is None and g.us_score + g.opp_score == 0 and g.period <= 1) or (prev and prev.get("state") == "pre"):
            frames = [(effects.framed(f"KICKOFF!\n{self.chant}", self.color, "white"), effects.transition("curtain"))]
            anim = "slot_machine"
        elif prev:
            gained = g.us_score - int(prev.get("us", 0))
            frames = self._score_frames(gained, g.us_name)
            anim = "fireworks" if gained >= 6 else None
        self._kvset(key, {"state": "in", "us": g.us_score, "opp": g.opp_score})
        return Message(grid=live_grid(g, self.color, self.show_clock),
                       priority=EFFECT_PRIORITY if frames else LIVE_PRIORITY,
                       hold_seconds=self.live_interval * 4, hold_priority=LIVE_HOLD_FLOOR,
                       ttl_seconds=self.live_interval * 2, frames=frames, frame_gap=self.frame_gap,
                       animation=anim)

    def _final(self, g: Game) -> Message | None:
        key = f"nfl:final:{g.id}"
        if self._kv(key):
            return None  # already shown; fall back to the rotation (standings now include it)
        self._kvset(key, True)
        self._kvset(f"nfl:game:{g.id}", {"state": "post", "us": g.us_score, "opp": g.opp_score})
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

    def _gameday_alert(self, g: Game, now: dt.datetime, mins: float) -> Message | None:
        if self._kv(f"nfl:game:{g.id}") is None:
            self._kvset(f"nfl:game:{g.id}", {"state": "pre", "us": 0, "opp": 0})
        grid = gameday_grid(g, now, self.settings.zone, self.color)
        if mins <= 15:
            return Message(grid=grid, priority=LIVE_PRIORITY, hold_seconds=180, hold_priority=LIVE_HOLD_FLOOR)
        if not self._kv(f"nfl:gameday:{g.id}"):
            self._kvset(f"nfl:gameday:{g.id}", True)
            return Message(grid=grid, priority=40, frame_gap=self.frame_gap,
                           frames=[(effects.checker(self.color, "white"), effects.transition("diagonal"))],
                           transition=effects.transition("wave"))
        return None  # the rotation shows the game-day screen the rest of the day

    async def _countdown(self, nxt: Game | None, now: dt.datetime):
        if not nxt:
            return None
        tz = self.settings.zone
        local = nxt.start.astimezone(tz)
        days = (local.date() - now.astimezone(tz).date()).days
        when = f"{local:%a %b} {local.day} {fmt_time(local)}".upper()
        if nxt.broadcast and len(when) + 1 + len(nxt.broadcast) <= 22:
            when += " " + nxt.broadcast.upper()
        return countdown_grid(f"{nxt.us_name} {nxt.vs} {nxt.opp_name}", days, self.color, footer=when)

    async def _standings(self, nxt: Game | None, now: dt.datetime):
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
            local = nxt.start.astimezone(self.settings.zone)
            lines.append(lr(f"NEXT {nxt.vs} {nxt.opp}", f"{local:%a} {fmt_time(local)}".upper()))
        return render_lines(lines[:6]).grid

    async def _rivals(self, nxt: Game | None, now: dt.datetime):
        try:
            data = await self._get("/scoreboard", ttl=300)
        except Exception as e:  # noqa: BLE001
            log.warning("scoreboard fetch failed: %s", e)
            return None
        found: dict[str, Game] = {}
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
                local = g.start.astimezone(tz)
                right = f"{local:%a} {fmt_time(local)}".upper()
            rows.append((g.us_name, g.us, f"{g.vs} {g.opp}", right))
        # team names when every row fits, otherwise abbreviations for all
        names_fit = all(len(f"{n} {m}".strip()) + 1 + len(r) <= 22 for n, _, m, r in rows)
        lines: list = [f"{{{self.color}}} THIS WEEK"] + [lr(f"{n if names_fit else a} {m}".strip(), r) for n, a, m, r in rows]
        return render_lines(lines, align="left").grid
