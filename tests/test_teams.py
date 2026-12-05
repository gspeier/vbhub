import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.playoffs import PlayoffsPlugin, playoff_rows
from vbhub.plugins.teams import TeamsPlugin, parse_match, parse_table, parse_teams
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

UTC = dt.timezone.utc


def comp(abbr, name, tid, score, home, winner=None):
    c = {"homeAway": "home" if home else "away", "id": tid, "score": {"displayValue": str(score)},
         "team": {"id": tid, "abbreviation": abbr, "shortDisplayName": name}}
    if winner is not None:
        c["winner"] = winner
    return c


def game(eid, date, state, us_score=0, opp_score=0, detail="", us_home=True, winner=None, series=None,
         a=("MIN", "Wild", "30"), b=("CHI", "Blackhawks", "4"), notes=None):
    c = {"competitors": [comp(*a, us_score, us_home, winner),
                         comp(*b, opp_score, not us_home, None if winner is None else not winner)],
         "status": {"type": {"state": state, "shortDetail": detail}},
         "broadcasts": [{"media": {"shortName": "ESPN+"}}]}
    if series:
        c["series"] = {"summary": series}
    if notes:
        c["notes"] = [{"headline": notes}]
    return {"id": eid, "date": date, "competitions": [c]}


class FakeTeams(TeamsPlugin):
    def __init__(self, monkeypatch):
        monkeypatch.setenv("VBHUB_TEAMS", "hockey/nhl:MIN:green, soccer/eng.1:359:red:ARSENAL")
        monkeypatch.setenv("VBHUB_TABLES", "soccer/eng.1")
        super().__init__(Settings(plugins=["teams"]), None, Store(":memory:"))
        self.clock = dt.datetime(2026, 12, 3, 18, tzinfo=UTC)
        self.games = [game("1", "2026-12-01T01:00Z", "post", 4, 2, "FINAL", winner=True),
                      game("2", "2026-12-06T01:00Z", "pre", us_home=False, b=("DAL", "Stars", "9"))]
        self.board = []

    def now(self):
        return self.clock

    async def _get(self, url, params=None, ttl=0):
        if "/nhl/teams/min/schedule" in url:
            if params and params.get("seasontype") == 3:
                return {"events": []}
            return {"team": {"shortDisplayName": "Wild", "recordSummary": "14-8-3",
                             "standingSummary": "2nd in Central Division"}, "events": self.games}
        if "/eng.1/teams/359/schedule" in url:
            return {"team": {"shortDisplayName": "Arsenal"}, "events": []}
        if url.endswith("/scoreboard"):
            return {"events": self.board}
        if url.endswith("/standings"):
            entries = [{"team": {"shortDisplayName": n}, "stats": [{"name": "rank", "value": r},
                        {"name": "gamesPlayed", "value": 14}, {"name": "points", "value": p}]}
                       for r, n, p in [(2, "Man City", 30), (1, "Arsenal", 33), (3, "Liverpool", 28)]]
            return {"children": [{"standings": {"entries": entries}}]}
        raise AssertionError(url)


def test_parse_teams():
    t = parse_teams("hockey/nhl:MIN:green, soccer/eng.1:359::arsenal, bad")
    assert [(x.league, x.key, x.color, x.label) for x in t] == [
        ("hockey/nhl", "MIN", "green", ""), ("soccer/eng.1", "359", "blue", "ARSENAL")]


def test_match_by_abbreviation_or_id():
    g = game("1", "2026-12-01T01:00Z", "post", 2, 2, "FT", a=("ARS", "Arsenal", "359"), b=("CHE", "Chelsea", "363"))
    m = parse_match(g, "359")
    assert m.us_name == "ARSENAL" and m.result == "D" and m.broadcast == "ESPN+"


def test_rotation_team_screen_then_table(monkeypatch):
    p = FakeTeams(monkeypatch)
    wild = to_ascii(asyncio.run(p.build()))
    assert "WILD" in wild and "14-8-3" in wild and "2ND IN CENTRAL" in wild
    assert "LAST  W 4-2" in wild and "VS CHI" in wild and "@ DAL" in wild and "ON ESPN+" in wild
    table = grid_to_text(asyncio.run(p.build()))          # Arsenal has no games yet: skipped to the table
    assert "PREMIER LEAGUE" in table and table.index("1 ARSENAL") < table.index("2 MAN CITY")
    assert parse_table({"children": []}) == []


def test_goal_and_win_interrupt(monkeypatch):
    p = FakeTeams(monkeypatch)
    live = game("3", "2026-12-03T17:30Z", "in", 0, 0, "1ST 10:00")
    p.games.append(live)
    p.board = [live]
    assert asyncio.run(p.watch()) is None and p.next_sleep() == 60      # first look: just remember the score
    scored = game("3", "2026-12-03T17:30Z", "in", 1, 0, "1ST 8:12")
    p.board = [scored]
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and m.animation == "fireworks" and "GOAL! WILD" in grid_to_text(m.grid)
    final = game("3", "2026-12-03T17:30Z", "post", 3, 1, "FINAL/OT", winner=True)
    p.games[-1] = final
    p.board = [final]
    p.clock = dt.datetime(2026, 12, 3, 20, 30, tzinfo=UTC)
    m = asyncio.run(p.watch())
    assert m.animation == "confetti" and "WILD WIN!" in grid_to_text(m.grid) and "FINAL/OT" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None                                # once


def test_loss_doesnt_interrupt(monkeypatch):
    p = FakeTeams(monkeypatch)
    p.games.append(game("4", "2026-12-03T15:00Z", "post", 1, 3, "FINAL", winner=False))
    assert asyncio.run(p.watch()) is None


def test_playoff_rows_series_and_games():
    tz = dt.timezone(dt.timedelta(hours=-6))
    data = {"events": [
        game("1", "2026-10-10T23:00Z", "post", 5, 3, "FINAL", a=("NYY", "Yankees", "10"), b=("BOS", "Red Sox", "2"),
             series="NYY leads series 1-0"),
        game("2", "2026-10-11T23:00Z", "post", 2, 4, "FINAL", a=("NYY", "Yankees", "10"), b=("BOS", "Red Sox", "2"),
             series="Series tied 1-1")]}
    rows = playoff_rows(data, "baseball/mlb", tz)
    assert len(rows) == 1 and rows[0].endswith("TIED 1-1")
    cfp = {"events": [game("5", "2026-12-20T01:00Z", "pre", a=("OSU", "Ohio State", "1"), b=("TEX", "Texas", "2"),
                           notes="College Football Playoff First Round"),
                      game("6", "2026-12-20T01:00Z", "pre", a=("MINN", "Minnesota", "1"), b=("X", "X", "3"),
                           notes="Some Bowl")]}
    rows = playoff_rows(cfp, "football/college-football", tz)
    assert len(rows) == 1 and "OSU" in rows[0] and "SAT 7P" in rows[0]
    assert all(len(r) <= 22 for r in rows)


def test_playoffs_skip_regular_season(monkeypatch):
    monkeypatch.setenv("VBHUB_PLAYOFFS", "football/nfl")
    p = PlayoffsPlugin(Settings(plugins=["playoffs"]), None, Store(":memory:"))

    async def fake(url, params=None, ttl=0, headers=None):
        return {"leagues": [{"season": {"type": {"type": 2}}}], "events": []}
    p.fetch_json = fake
    assert asyncio.run(p.build()) is None

    async def post(url, params=None, ttl=0, headers=None):
        return {"leagues": [{"season": {"type": {"type": 3}}}],
                "events": [game("7", "2027-01-11T21:30Z", "post", 31, 14, "FINAL", a=("HOU", "Texans", "1"),
                                b=("PIT", "Steelers", "2"))]}
    p.fetch_json = post
    out = grid_to_text(asyncio.run(p.build()))
    assert "NFL PLAYOFFS" in out and "PIT  14  HOU  31" in out
