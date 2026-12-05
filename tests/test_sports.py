"""What the sports sources share: the game record, ESPN parsing, score rows, and the live-game memory."""
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.sports import Game, SportsPlugin, broadcast, espn_game, score, score_rows, when
from vbhub.render import cell_len
from vbhub.store import Store

UTC = dt.timezone.utc


def game(us=0, opp=0, state="post", won=None, home=True, draw=None):
    g = Game("1", dt.datetime(2026, 12, 6, 21, 25, tzinfo=UTC), state, "PHI", "EAGLES", us, "DAL", "COWBOYS",
             opp, home, won)
    if draw:
        g.draw = draw
    return g


def test_results_and_draws():
    assert game(24, 17).result == "W" and game(17, 24).result == "L"
    assert game(17, 24, won=True).result == "W"                     # the feed's word wins (a shootout, say)
    assert game(1, 1).result == "T" and game(1, 1, draw="D").result == "D"
    assert game(1, 1, state="in", draw="D").result == "T"           # still level, not a draw yet
    assert game(home=True).vs == "VS" and game(home=False).vs == "@"


def test_espn_event_from_either_side():
    ev = {"id": "9", "date": "2026-12-06T21:25Z", "competitions": [{
        "competitors": [{"homeAway": "home", "id": "21", "score": "24", "winner": True,
                         "team": {"id": "21", "abbreviation": "PHI", "shortDisplayName": "Eagles"}},
                        {"homeAway": "away", "id": "6", "score": {"displayValue": "17"},
                         "team": {"id": "6", "abbreviation": "DAL", "shortDisplayName": "Cowboys"}}],
        "status": {"type": {"state": "post"}}, "broadcasts": [{"media": {"shortName": "fox"}}]}]}
    fields, _ = espn_game(ev, "PHI")
    g = Game(**fields)
    assert (g.us, g.us_score, g.opp_score, g.home, g.won, g.broadcast) == ("PHI", 24, 17, True, True, "FOX")
    fields, _ = espn_game(ev, "6")                                  # by ESPN id
    assert fields["us_name"] == "COWBOYS" and fields["home"] is False and fields["won"] is None
    assert espn_game(ev, "NYG") is None
    assert score({"score": None}) == 0 and broadcast({"broadcasts": [{"names": ["NBC"]}]}) == "NBC"


def test_score_rows_away_team_on_top():
    away, home = score_rows(game(24, 17), "green")
    assert away.startswith("{white} COWBOYS") and home.startswith("{green} EAGLES") and home.endswith("24")
    us, _ = score_rows(game(24, 17, home=False), "green", ball="us")
    assert us.endswith("24 {yellow}") and cell_len(us) == 22
    _, them = score_rows(game(24, 17, home=False), "green", ball="")
    assert them.endswith("17  ")                                   # room for the ball, nobody has it
    assert when(dt.datetime(2026, 12, 6, 21, 25, tzinfo=UTC), dt.timezone(dt.timedelta(hours=-6))) == "SUN 3:25P"


def test_live_game_memory():
    class P(SportsPlugin):
        name = "p"
    p = P(Settings(), None, Store(":memory:"))
    assert p.next_sleep() == p.interval
    assert p.last_score("game:1", game(0, 0)) is None               # first look
    assert p.last_score("game:1", game(7, 0), "in") == {"us": 0, "opp": 0}
    assert p.kv("game:1") == {"state": "in", "us": 7, "opp": 0}
    assert p.once("final:1") and not p.once("final:1")
