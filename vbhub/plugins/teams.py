"""More teams, any league ESPN covers: hockey, basketball, college sports, soccer.

  {green} WILD        14-8-3
  2ND IN CENTRAL DIVISION
  LAST  W 4-2 VS CHI
  NEXT  SAT 7P @ DAL
  ON ESPN+

Each team gets a screen in turn: record, standing, last result and next game. During a game the
screen is the live score, and the big moments interrupt: a goal or a touchdown by your team
(fireworks), and a win (confetti). Basketball doesn't interrupt for baskets, only for the win.

Data: ESPN's public site API (unofficial; the same one the NFL and MLB screens use).
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from ..fmt import clock as fmt_time, parse_time
from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

SITE = "https://site.api.espn.com/apis/site/v2/sports/"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/"
log = logging.getLogger("vbhub.teams")

LEAGUES = {"hockey/nhl": "NHL", "basketball/nba": "NBA", "basketball/wnba": "WNBA",
           "football/nfl": "NFL", "baseball/mlb": "MLB", "football/college-football": "NCAA FOOTBALL",
           "basketball/mens-college-basketball": "NCAA HOOPS", "basketball/womens-college-basketball": "NCAA HOOPS",
           "soccer/eng.1": "PREMIER LEAGUE", "soccer/usa.1": "MLS", "soccer/uefa.champions": "CHAMPIONS LEAGUE"}
# college scoreboards only list ranked games unless asked for the whole division
GROUPS = {"football/college-football": "80", "basketball/mens-college-basketball": "50",
          "basketball/womens-college-basketball": "50"}


@dataclass
class Team:
    league: str
    key: str            # abbreviation or ESPN id
    color: str = "blue"
    label: str = ""

    @property
    def sport(self) -> str:
        return self.league.split("/")[0]


def parse_teams(spec: str) -> list[Team]:
    out = []
    for part in (spec or "").split(","):
        bits = [b.strip() for b in part.strip().split(":")]
        if len(bits) < 2 or not bits[0] or not bits[1]:
            continue
        out.append(Team(bits[0].lower(), bits[1].upper(), (bits[2] if len(bits) > 2 and bits[2] else "blue").lower(),
                        bits[3].upper() if len(bits) > 3 else ""))
    return out


@dataclass
class Match:
    id: str
    start: dt.datetime
    state: str          # pre | in | post
    detail: str         # ESPN's short status: "2ND 12:41", "HALFTIME", "FINAL/OT", "67'"
    us: str
    us_name: str
    us_score: int
    opp: str
    opp_name: str
    opp_score: int
    home: bool
    won: bool | None
    broadcast: str = ""
    series: str = ""

    @property
    def vs(self) -> str:
        return "VS" if self.home else "@"

    @property
    def result(self) -> str:
        if self.won is True:
            return "W"
        if self.won is False and self.us_score != self.opp_score:
            return "L"
        if self.us_score == self.opp_score:
            return "D" if self.state == "post" else "T"
        return "W" if self.us_score > self.opp_score else "L"


def _score(c: dict) -> int:
    s = c.get("score")
    if isinstance(s, dict):
        s = s.get("displayValue", s.get("value"))
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _is(c: dict, key: str) -> bool:
    t = c.get("team") or {}
    return key in (str(t.get("abbreviation", "")).upper(), str(t.get("id", "")), str(c.get("id", "")))


def _name(c: dict) -> str:
    t = c.get("team") or {}
    return str(t.get("shortDisplayName") or t.get("name") or t.get("abbreviation") or "").upper()


def parse_match(ev: dict, key: str) -> Match | None:
    comp = (ev.get("competitions") or [{}])[0]
    cs = comp.get("competitors") or []
    me = next((c for c in cs if _is(c, key)), None)
    other = next((c for c in cs if c is not me), None)
    when = ev.get("date") or comp.get("date")
    if not me or not other or not when:
        return None
    st = (comp.get("status") or ev.get("status") or {}).get("type") or {}
    bc = ""
    for b in comp.get("broadcasts") or []:
        bc = str((b.get("media") or {}).get("shortName") or (b.get("names") or [""])[0] or "")
        if bc:
            break
    return Match(id=str(ev.get("id") or comp.get("id")), start=parse_time(when), state=str(st.get("state") or "pre"),
                 detail=str(st.get("shortDetail") or st.get("description") or "").upper(),
                 us=str((me.get("team") or {}).get("abbreviation", key)).upper(), us_name=_name(me),
                 us_score=_score(me), opp=str((other.get("team") or {}).get("abbreviation", "")).upper(),
                 opp_name=_name(other), opp_score=_score(other), home=me.get("homeAway") == "home",
                 won=me.get("winner") if isinstance(me.get("winner"), bool) else None,
                 broadcast=bc.upper(), series=str((comp.get("series") or {}).get("summary") or "").upper())


# ---------------------------------------------------------------- screens ----
def _rows(m: Match, color: str) -> list[str]:
    us = lr(f"{{{color}}} {m.us_name}", str(m.us_score))
    them = lr(f"{{white}} {m.opp_name}", str(m.opp_score))
    return [them, us] if m.home else [us, them]          # away team on top


def live_grid(t: Team, m: Match, head: str | None = None):
    lines = [head or LEAGUES.get(t.league, t.league.split("/")[-1].upper())] + _rows(m, t.color)
    lines += ["", m.detail[:22], m.series[:22] or (f"ON {m.broadcast}"[:22] if m.broadcast else "")]
    return render_lines(lines).grid


def final_grid(t: Team, m: Match, name: str):
    head = "FINAL" + ("/OT" if "OT" in m.detail else "/SO" if "SO" in m.detail else "")
    tail = f"{name} WIN!" if m.result == "W" else ""
    return render_lines([head] + _rows(m, t.color) + ["", tail, m.series[:22]]).grid


def _when(t: dt.datetime, tz) -> str:
    local = t.astimezone(tz)
    return f"{local:%a} {fmt_time(local)}".upper()


def short_standing(text: str) -> str:
    """ "2nd in Central Division" -> "2ND IN CENTRAL" when the long form doesn't fit."""
    text = text.upper()
    for long, short in ((" DIVISION", ""), (" CONFERENCE", " CONF"), ("EASTERN", "EAST"), ("WESTERN", "WEST")):
        if len(text) > 22:
            text = text.replace(long, short)
    return text[:22]


def team_grid(t: Team, name: str, record: str, standing: str, last: Match | None, nxt: Match | None, tz):
    lines = [lr(f"{{{t.color}}} {name}", record) if record else f"{{{t.color}}} {name}",
             short_standing(standing)]
    if last:
        lines.append(lr(f"LAST  {last.result} {last.us_score}-{last.opp_score}", f"{last.vs} {last.opp}"))
    if nxt:
        lines.append(lr(f"NEXT  {_when(nxt.start, tz)}", f"{nxt.vs} {nxt.opp}"))
        if nxt.broadcast:
            lines.append(f"ON {nxt.broadcast}"[:22])
    return render_lines(lines, align="left").grid


def table_grid(league: str, rows: list[tuple[int, str, int, int]]):
    """rows: (rank, name, played, points)"""
    lines = [lr(LEAGUES.get(league, league.split("/")[-1].upper())[:16], "P PTS")]
    for rank, name, played, pts in rows[:5]:
        lines.append(lr(f"{rank} {name}"[:15], f"{played:>2} {pts:>3}"))
    return render_lines(lines, align="left").grid


def parse_table(data: dict) -> list[tuple[int, str, int, int]]:
    entries = []
    for child in data.get("children") or [data]:
        entries += (child.get("standings") or {}).get("entries") or []
    rows = []
    for e in entries:
        stats = {s.get("name"): s.get("value") for s in e.get("stats") or []}
        t = e.get("team") or {}
        name = str(t.get("shortDisplayName") or t.get("abbreviation") or "").upper()
        try:
            rows.append((int(stats.get("rank") or 0), name, int(stats.get("gamesPlayed") or 0), int(stats.get("points") or 0)))
        except (TypeError, ValueError):
            continue
    rows.sort(key=lambda r: (r[0] or 99, -r[3]))
    return [(i + 1 if not r[0] else r[0], *r[1:]) for i, r in enumerate(rows)]


# ----------------------------------------------------------------- plugin ----
class TeamsPlugin(Plugin):
    name = "teams"
    title = "Teams"
    about = "More teams (ESPN, no key)"
    options = [
        Opt("teams", "", "league path : team abbreviation or ESPN id : tile color : optional name, comma-separated",
            example="hockey/nhl:MIN:green,basketball/nba:MIN:blue,football/college-football:MINN:red,"
                    "basketball/mens-college-basketball:MINN:red"),
        Opt("tables", [], "League tables (top five), e.g. soccer/eng.1 for the Premier League",
            example="soccer/eng.1"),
        Opt("teams_live_interval", 60.0, "Seconds between live-score checks", low=10),
    ]
    default_interval = 600

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.teams = parse_teams(self.get("teams"))
        self.tables = [x.lower() for x in self.get("tables")]
        self.live_interval = self.get("teams_live_interval")
        self._sleep = self.interval

    def next_sleep(self) -> float:
        return self._sleep

    async def _get(self, url: str, params: dict | None = None, ttl: float = 0):
        return await self.fetch_json(url, params, ttl)

    async def schedule(self, t: Team) -> tuple[dict, list[Match]]:
        data = await self._get(f"{SITE}{t.league}/teams/{t.key.lower()}/schedule", ttl=1800)
        out = {m.id: m for m in (parse_match(ev, t.key) for ev in data.get("events") or []) if m}
        if t.league in ("hockey/nhl", "basketball/nba", "basketball/wnba"):
            try:                                                  # playoff games live on their own list
                post = await self._get(f"{SITE}{t.league}/teams/{t.key.lower()}/schedule", {"seasontype": 3}, ttl=1800)
                out.update({m.id: m for m in (parse_match(ev, t.key) for ev in post.get("events") or []) if m})
            except Exception:  # noqa: BLE001
                pass
        return data.get("team") or {}, sorted(out.values(), key=lambda m: m.start)

    async def live(self, t: Team, m: Match) -> Match:
        """Fresh score from the league scoreboard (the schedule lags)."""
        params = {"dates": m.start.astimezone(self.settings.zone).strftime("%Y%m%d")}
        if t.league in GROUPS:
            params["groups"] = GROUPS[t.league]
        try:
            data = await self._get(f"{SITE}{t.league}/scoreboard", params, ttl=0)
        except Exception as e:  # noqa: BLE001
            log.warning("teams: scoreboard for %s failed: %s", t.league, e)
            return m
        for ev in data.get("events") or []:
            if str(ev.get("id")) == m.id:
                return parse_match(ev, t.key) or m
        return m

    def _active(self, games: list[Match], now: dt.datetime) -> Match | None:
        for m in games:
            if m.state == "in" or (m.state == "pre" and dt.timedelta(0) <= now - m.start <= dt.timedelta(hours=4)):
                return m
        return None

    # -- interrupts --
    async def watch(self):
        now = self.now()
        sleep = self.interval
        for t in self.teams:
            try:
                info, games = await self.schedule(t)
            except Exception as e:  # noqa: BLE001
                log.warning("teams: schedule for %s %s failed: %s", t.league, t.key, e)
                continue
            name = t.label or str(info.get("shortDisplayName") or t.key).upper()
            soon = [m for m in games if m.state == "pre" and dt.timedelta(0) < m.start - now <= dt.timedelta(minutes=30)]
            if soon:
                sleep = min(sleep, 120)
            m = self._active(games, now)
            recent = [g for g in games if g.state == "post" and dt.timedelta(0) <= now - g.start <= dt.timedelta(hours=6)]
            if m:
                sleep = min(sleep, self.live_interval)
                m = await self.live(t, m)
                msg = self._moment(t, m, name)
                if msg:
                    self._sleep = sleep
                    return msg
            for g in recent:
                msg = self._win(t, g, name)
                if msg:
                    self._sleep = sleep
                    return msg
        self._sleep = sleep
        return None

    def _moment(self, t: Team, m: Match, name: str) -> Message | None:
        key = f"game:{t.league}:{m.id}"
        prev = self.kv(key)
        if m.state == "post":
            return self._win(t, m, name)
        self.kv_set(key, {"us": m.us_score})
        if prev is None or m.us_score <= int(prev.get("us", 0)) or t.sport == "basketball":
            return None
        word = {"hockey": "GOAL!", "soccer": "GOAL!", "football": "TOUCHDOWN!" if m.us_score - int(prev["us"]) >= 6
                else "SCORE!", "baseball": "RUNS!"}.get(t.sport, "SCORE!")
        return Message(grid=live_grid(t, m, f"{{{t.color}}} {word} {name}"), priority=95, hold_seconds=45, hold_priority=20,
                       ttl_seconds=180, key=f"teams:{t.key}", animation="fireworks" if word != "SCORE!" else None)

    def _win(self, t: Team, m: Match, name: str) -> Message | None:
        key = f"final:{t.league}:{m.id}"
        if m.state != "post" or self.kv(key):
            return None
        self.kv_set(key, True)
        if m.result != "W":
            return None                                           # a loss just shows in the rotation
        return Message(grid=final_grid(t, m, name), priority=PRIORITIES["high"], hold_seconds=900, hold_priority=20,
                       ttl_seconds=3 * 3600, key=f"teams:{t.key}", animation="confetti")

    # -- rotation --
    async def build(self):
        screens = [("team", t) for t in self.teams] + [("table", x) for x in self.tables]
        if not screens:
            raise ValueError("set VBHUB_TEAMS (and/or VBHUB_TABLES)")
        now = self.now()
        for _ in range(len(screens)):
            kind, what = screens[self.next_turn() % len(screens)]
            try:
                out = await (self._team(what, now) if kind == "team" else self._table(what))
            except Exception as e:  # noqa: BLE001
                log.warning("teams: %s %s failed: %s", kind, what, e)
                continue
            if out is not None:
                return out
        return None

    async def _team(self, t: Team, now: dt.datetime):
        info, games = await self.schedule(t)
        name = t.label or str(info.get("shortDisplayName") or info.get("name") or t.key).upper()
        m = self._active(games, now)
        if m:
            return live_grid(t, await self.live(t, m), f"{{{t.color}}} {name}")
        past = [g for g in games if g.state == "post"]
        nxt = next((g for g in games if g.state == "pre" and g.start > now), None)
        if not past and not nxt:
            return None                                          # off season
        return team_grid(t, name, str(info.get("recordSummary") or ""), str(info.get("standingSummary") or ""),
                         past[-1] if past else None, nxt, self.settings.zone)

    async def _table(self, league: str):
        data = await self._get(f"{STANDINGS}{league}/standings", ttl=3600)
        rows = parse_table(data)
        return table_grid(league, rows) if rows else None
