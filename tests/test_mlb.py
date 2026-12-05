"""Yankees (MLB)."""
import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.mlb import MLBPlugin, live_grid, parse_mlb_game
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

UTC = dt.timezone.utc


def txt(out):
    return grid_to_text(out.grid if isinstance(out, Message) else out)


# ------------------------------------------------------------------ MLB ----
def mgame(pk, date, state, nyy=0, bos=0, inning=0, half="", outs=0, balls=0, strikes=0, offense=None,
          winner=None, gtype="R", detailed=None):
    def side(abbr, name, tid, score, w):
        d = {"team": {"id": tid, "abbreviation": abbr, "teamName": name}, "score": score}
        if w is not None:
            d["isWinner"] = w
        return d
    return {"gamePk": pk, "gameDate": date, "gameType": gtype,
            "status": {"abstractGameState": state, "detailedState": detailed or state},
            "teams": {"away": side("BOS", "Red Sox", 111, bos, None if winner is None else not winner),
                      "home": side("NYY", "Yankees", 147, nyy, winner)},
            "linescore": {"currentInning": inning, "inningState": half, "outs": outs, "balls": balls,
                          "strikes": strikes, "offense": offense or {}}}


class FakeMLB(MLBPlugin):
    def __init__(self, live="rotate"):
        s = Settings(plugins=["mlb"])
        super().__init__(s, None, Store(":memory:"))
        self.live_mode = live
        self.clock = dt.datetime(2027, 4, 10, 20, tzinfo=UTC)
        self.game = mgame(1, "2027-04-10T23:05:00Z", "Preview")
        self.pbp = {"allPlays": [], "scoringPlays": []}

    def now(self):
        return self.clock

    async def _get(self, path, params=None, ttl=0):
        if path == "/schedule":
            return {"dates": [{"games": [self.game, mgame(9, "2027-03-01T18:00:00Z", "Preview", gtype="S")]}]}
        if path.endswith("/playByPlay"):
            return self.pbp
        if path == "/standings":
            teams = [{"team": {"teamName": n}, "wins": w, "losses": l, "gamesBack": gb, "divisionRank": str(i + 1)}
                     for i, (n, w, l, gb) in enumerate([("Yankees", 8, 2, "-"), ("Orioles", 6, 4, "2.0"),
                                                         ("Red Sox", 5, 5, "3.0"), ("Rays", 4, 6, "4.0"), ("Blue Jays", 2, 8, "6.0")])]
            return {"records": [{"division": {"id": 201}, "teamRecords": teams}]}

    def w(self):
        return asyncio.run(self.watch())

    def b(self):
        return asyncio.run(self.build())


def test_mlb_live_grid_bases_outs_count():
    g = parse_mlb_game(mgame(1, "2027-04-10T23:05:00Z", "Live", 3, 2, 7, "Bottom", 2, 3, 1,
                             {"first": {}, "third": {}}), "NYY")
    lines = to_ascii(live_grid(g)).splitlines()
    assert lines[1].startswith("|█ RED SOX") and lines[2].startswith("|█ YANKEES")
    assert lines[4].startswith("|BOT 7") and lines[4].endswith(" █ |")       # second base (empty, white)
    assert lines[5].startswith("|OUTS ███") and lines[5].endswith("█ █|")    # third and first
    assert "COUNT 3-1" in lines[6]


def test_mlb_home_run_effect_and_rotate_mode():
    p = FakeMLB("rotate")
    p.w()                                                             # pre-game: records 0-0
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Live", 0, 0, 1, "Bottom")
    assert p.w() is None                                              # rotate mode: no takeover
    assert "BOT 1" in txt(p.b())                                      # ...but it's in the rotation
    p.pbp = {"allPlays": [{"result": {"eventType": "home_run", "rbi": 2}, "matchup": {"batter": {"fullName": "Aaron Judge"}}}],
             "scoringPlays": [0]}
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Live", 2, 0, 1, "Bottom")
    m = p.w()
    assert m.priority == 95 and "HOME RUN!" in grid_to_text(m.frames[0][0]) and "JUDGE" in grid_to_text(m.frames[0][0])
    p.pbp["allPlays"][0]["result"]["rbi"] = 4
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Live", 6, 0, 2, "Bottom")
    assert "GRAND SLAM!" in grid_to_text(p.w().frames[1][0])
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Final", 6, 1, 9, "Top", winner=True)
    m = p.w()
    assert "THEEEE YANKEES WIN!" in grid_to_text(m.frames[1][0]) and "YANKEES WIN!" in txt(m)
    assert p.w() is None


def test_mlb_hold_mode_and_rotation_screens():
    p = FakeMLB("hold")
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Live", 1, 0, 3, "Top", 1)
    m = p.w()
    assert m.priority == 70 and m.hold_priority == 60
    p2 = FakeMLB()
    p2.clock = dt.datetime(2027, 3, 1, 18, tzinfo=UTC)              # offseason: opening-day countdown
    assert "DAYS UNTIL" in to_ascii(p2.b())
    st = to_ascii(p2.b())
    assert "AL EAST" in st and "W-L  GB" in st
    assert "|YANKEES       8-2    -|" in st and "|BLUE JAYS     2-8  6.0|" in st


def test_mlb_postponed_is_ignored():
    p = FakeMLB()
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Final", detailed="Postponed")
    assert p.w() is None
