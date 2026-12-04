"""Playoffs: who's left and who plays when, only while a league is in its postseason.

  {red} NFL PLAYOFFS
  HOU 31  PIT 14     F
  PHI 24  LAR 17     F
  BUF  -  KC   SUN 2P
  NYY-BOS  NYY LEADS 2-1      <- series sports show the series

Leagues not in their playoffs are skipped, so this costs nothing the rest of the year. College
football shows the College Football Playoff games only, not every bowl. A league with more games
than fit shows its pages back to back.
"""
from __future__ import annotations

import logging

from ..fmt import clock as fmt_time, parse_time
from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin, Screens
from .teams import SITE, _score

log = logging.getLogger("vbhub.playoffs")

TITLES = {"football/nfl": "NFL PLAYOFFS", "baseball/mlb": "MLB POSTSEASON", "hockey/nhl": "NHL PLAYOFFS",
          "basketball/nba": "NBA PLAYOFFS", "basketball/wnba": "WNBA PLAYOFFS",
          "football/college-football": "CFP", "soccer/usa.1": "MLS PLAYOFFS"}
COLORS = {"football/nfl": "blue", "baseball/mlb": "red", "hockey/nhl": "white", "basketball/nba": "orange",
          "football/college-football": "green"}
PER_PAGE = 5


def in_postseason(data: dict) -> bool:
    for lg in data.get("leagues") or []:
        t = ((lg.get("season") or {}).get("type") or {})
        if str(t.get("type")) == "3" or str(t.get("id")) == "3":
            return True
    return any(str((ev.get("season") or {}).get("type")) == "3" for ev in data.get("events") or [])


def _is_cfp(ev: dict) -> bool:
    comp = (ev.get("competitions") or [{}])[0]
    notes = " ".join(str(n.get("headline") or "") for n in comp.get("notes") or []).upper()
    return "PLAYOFF" in notes or "CFP" in notes


def game_row(ev: dict, tz) -> tuple[str, str] | None:
    """(series key or game id, the row). Series sports collapse to one row per series."""
    comp = (ev.get("competitions") or [{}])[0]
    cs = comp.get("competitors") or []
    if len(cs) != 2:
        return None
    away, home = sorted(cs, key=lambda c: c.get("homeAway") != "away")
    a, h = (str((c.get("team") or {}).get("abbreviation", "")).upper()[:4] for c in (away, home))
    series = (comp.get("series") or {}).get("summary")
    if series:
        key = "-".join(sorted([a, h]))
        text = str(series).upper().replace(" SERIES", "").replace("SERIES ", "").replace(" THE", "")
        return key, lr(f"{a}-{h}", text[: 22 - len(a) - len(h) - 2])
    st = (comp.get("status") or {}).get("type") or {}
    state = st.get("state")
    if state == "pre":
        local = parse_time(ev.get("date") or comp.get("date")).astimezone(tz)
        return str(ev.get("id")), lr(f"{a:<4} -  {h}", f"{local:%a} {fmt_time(local)}".upper())
    sa, sh = _score(away), _score(home)
    right = "F" if state == "post" else str(st.get("shortDetail") or "").upper().split(" - ")[-1][:5]
    return str(ev.get("id")), lr(f"{a:<4}{sa:>3}  {h:<4}{sh:>3}", right)


def playoff_rows(data: dict, league: str, tz) -> list[str]:
    seen: dict[str, str] = {}
    events = sorted(data.get("events") or [], key=lambda e: str(e.get("date") or ""))
    for ev in events:
        if league == "football/college-football" and not _is_cfp(ev):
            continue
        r = game_row(ev, tz)
        if r:
            seen[r[0]] = r[1]                                     # the latest game of a series wins
    return list(seen.values())


class PlayoffsPlugin(Plugin):
    name = "playoffs"
    title = "Playoffs"
    about = "Playoff screens, shown only while each league is in its postseason"
    options = [Opt("playoffs", ["football/nfl", "baseball/mlb", "hockey/nhl", "basketball/nba",
                                "football/college-football"], "Leagues to follow, as ESPN paths")]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.leagues = [x.lower() for x in self.get("playoffs")]

    async def screens(self) -> list[list]:
        """Each league in its postseason: its pages."""
        out = []
        for lg in self.leagues:
            params = {"groups": "80"} if lg == "football/college-football" else None
            try:
                data = await self.fetch_json(f"{SITE}{lg}/scoreboard", params, ttl=1800)
            except Exception as e:  # noqa: BLE001
                log.warning("playoffs: %s failed: %s", lg, e)
                continue
            if not in_postseason(data):
                continue
            rows = playoff_rows(data, lg, self.settings.zone)
            title = TITLES.get(lg, lg.split("/")[-1].upper() + " PLAYOFFS")
            pages = [rows[i:i + PER_PAGE] for i in range(0, len(rows), PER_PAGE)]
            league = []
            for n, page in enumerate(pages, 1):
                head = f"{{{COLORS.get(lg, 'violet')}}} {title}" + (f" {n}/{len(pages)}" if len(pages) > 1 else "")
                league.append(render_lines([head] + page, align="left").grid)
            if league:
                out.append(league)
        return out

    async def build(self):
        leagues = await self.screens()
        if not leagues:
            return None
        pages = leagues[self.next_turn() % len(leagues)]
        return Screens(*pages) if len(pages) > 1 else pages[0]           # a league's pages back to back
