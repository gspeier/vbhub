import asyncio
import datetime as dt

from vbhub import charset
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.plugins.nfl import NFLPlugin, live_grid, parse_game
from vbhub.render import grid_to_text, render_lines, render_text, to_ascii
from vbhub.scheduler import Message, Scheduler
from vbhub.store import Store

UTC = dt.timezone.utc
KICK = "2026-12-06T21:25Z"   # Sun 3:25p Central


def comp(abbr, name, tid, score, home, winner=None):
    c = {"homeAway": "home" if home else "away", "id": tid, "score": str(score),
         "team": {"id": tid, "abbreviation": abbr, "shortDisplayName": name}}
    if winner is not None:
        c["winner"] = winner
    return c


def event(eid, date, state, us=0, opp=0, period=0, clock="", desc="Scheduled", sit=None,
          a=("PHI", "Eagles", "21"), b=("DAL", "Cowboys", "6"), us_home=False, winner=None):
    return {"id": eid, "date": date, "competitions": [{
        "competitors": [comp(*a, us, us_home, winner), comp(*b, opp, not us_home,
                                                           None if winner is None else not winner)],
        "status": {"period": period, "displayClock": clock, "type": {"state": state, "description": desc}},
        "situation": sit or {}, "broadcasts": [{"names": ["FOX"]}]}]}


def team(name, rank, rec):
    return {"team": {"shortDisplayName": name, "standingSummary": f"{rank} in NFC East",
                     "record": {"items": [{"type": "total", "summary": rec}]}}}


class FakeNFL(NFLPlugin):
    def __init__(self):
        super().__init__(Settings(plugins=["nfl"]), None, Store(":memory:"))
        self.clock = dt.datetime(2026, 12, 1, 18, tzinfo=UTC)
        self.game = event("401", KICK, "pre")
        self.week = []

    def now(self):
        return self.clock

    async def _get(self, path, params=None, ttl=0):
        if path.endswith("/schedule"):
            nxt = event("402", "2026-12-14T01:20Z", "pre", b=("WSH", "Commanders", "28"))
            return {"events": [self.game, nxt]} if params["seasontype"] == 2 else {"events": []}
        if path == "/scoreboard":
            return {"events": [self.game] + self.week}
        return {"/teams/phi": team("Eagles", "1st", "10-2"), "/teams/dal": team("Cowboys", "2nd", "7-5"),
                "/teams/nyg": team("Giants", "4th", "3-9"), "/teams/wsh": team("Commanders", "3rd", "5-7")}[path]

    def run(self):
        return asyncio.run(self.build())

    def watch_now(self):
        return asyncio.run(self.watch())


def txt(out):
    grid = out.grid if isinstance(out, Message) else out
    return grid_to_text(grid)


def test_rotation_on_off_days():
    p = FakeNFL()
    p.week = [event("9", "2026-11-30T18:00Z", "post", 17, 24, a=("NYG", "Giants", "19"),
                    b=("WSH", "Commanders", "28"), us_home=True, winner=False, desc="Final")]
    countdown = to_ascii(p.run())
    assert "DAYS UNTIL" in countdown and "COWBOYS" in countdown
    assert countdown.splitlines()[6].strip("| ") == "SUN DEC 6 3:25P FOX"     # kickoff day, time, network
    standings = txt(p.run())
    assert "NFC EAST" in standings and "1 EAGLES" in standings and "4 GIANTS" in standings
    assert " ".join(standings.split()).endswith("NEXT @ DAL SUN 3:25P")
    rivals = txt(p.run())
    flat = " ".join(rivals.split())
    assert "THIS WEEK" in rivals and "NYG VS WSH L 17-24" in flat and "WSH @ NYG W 24-17" in flat
    assert "PHI @ DAL SUN 3:25P" in flat and "DAL VS PHI SUN 3:25P" in flat   # time at the far right
    assert p.next_sleep() == p.interval


def test_full_game_day():
    p = FakeNFL()
    # Game-day morning: checkerboard effect once (watch), game-day screen in the rotation (build)
    p.clock = dt.datetime(2026, 12, 6, 15, tzinfo=UTC)
    m = p.watch_now()
    assert "GAME DAY!" in txt(m) and "KICKOFF 3:25P FOX" in txt(m) and "IN 6H 25M" in txt(m)
    assert len(m.frames) == 1 and m.priority == 40
    assert p.watch_now() is None
    assert "GAME DAY!" in txt(p.run())
    # 10 minutes before kickoff: takes over the board
    p.clock = dt.datetime(2026, 12, 6, 21, 15, tzinfo=UTC)
    m = p.watch_now()
    assert m.priority == 70 and m.hold_priority == 60 and p.next_sleep() == 60

    # Kickoff
    p.clock = dt.datetime(2026, 12, 6, 21, 30, tzinfo=UTC)
    p.game = event("401", KICK, "in", 0, 0, 1, "15:00", "In Progress")
    m = p.watch_now()
    assert "KICKOFF!" in grid_to_text(m.frames[0][0]) and p.next_sleep() == 30
    assert m.animation == "slot_machine"
    p.game = event("401", KICK, "in", 0, 0, 1, "9:12", "In Progress",
                   sit={"possession": "21", "isRedZone": True, "downDistanceText": "1st & Goal at DAL 4"})
    m = p.watch_now()
    assert m.frames == [] and "RED ZONE" in txt(m) and "1ST & GOAL AT DAL 4" in txt(m)
    p.game = event("401", KICK, "in", 7, 0, 1, "8:40", "In Progress")
    m = p.watch_now()
    assert m.priority == 95 and "TOUCHDOWN!" in grid_to_text(m.frames[1][0])
    assert m.animation == "fireworks"
    p.game = event("401", KICK, "in", 7, 3, 2, "2:00", "In Progress")
    assert p.watch_now().frames == []
    p.game = event("401", KICK, "in", 10, 3, 2, "0:04", "In Progress")
    assert "FIELD GOAL!" in grid_to_text(p.watch_now().frames[0][0])
    p.game = event("401", KICK, "in", 10, 3, 2, "0:00", "Halftime")
    assert "HALFTIME" in txt(p.watch_now())

    # Final: win sequence once, then nothing more from watch
    p.clock = dt.datetime(2026, 12, 7, 0, 40, tzinfo=UTC)
    p.game = event("401", KICK, "post", 24, 17, 4, "0:00", "Final", winner=True)
    m = p.watch_now()
    assert "FINAL" in txt(m) and "EAGLES WIN!" in txt(m) and m.priority == 90 and len(m.frames) == 3
    assert "E-A-G-L-E-S" in grid_to_text(m.frames[1][0])
    assert m.animation == "confetti"
    assert p.watch_now() is None


def test_loss_is_quiet():
    p = FakeNFL()
    p.clock = dt.datetime(2026, 12, 7, 0, 40, tzinfo=UTC)
    p.game = event("401", KICK, "post", 13, 20, 4, "0:00", "Final", winner=False)
    m = p.watch_now()
    assert m.frames == [] and m.priority == 50 and "WIN" not in txt(m)


def test_live_grid_layout_and_possession():
    g = parse_game(event("1", KICK, "in", 14, 10, 3, "4:12", "In Progress",
                         sit={"possession": "6", "downDistanceText": "3rd & 7 at PHI 34"}), "PHI")
    grid = live_grid(g)
    lines = to_ascii(grid).splitlines()
    assert lines[1].startswith("|█ EAGLES") and lines[1].rstrip("|").endswith("14  ")
    assert lines[2].startswith("|█ COWBOYS") and lines[2].endswith("10 █|")   # Dallas has the ball
    assert "Q3 4:12" in lines[4] and "3RD & 7 AT PHI 34" in lines[5]


def test_routine_update_keeps_pending_celebration():
    async def go():
        s = Scheduler(VirtualDriver(echo=False), min_interval=100)
        s.last_write_at = 10**12
        party = Message(grid=render_text("TD").grid, priority=95, key="plugin:nfl", frames=[(render_text("X").grid, None)])
        s.submit(party)
        s.submit(Message(grid=render_text("7-0").grid, priority=70, key="plugin:nfl"))
        return s.pending()
    [m] = asyncio.run(go())
    assert m.frames and m.priority == 95 and grid_to_text(m.grid) == "7-0"


def test_hold_floor_lets_scoreboard_through_but_not_rotation():
    async def go():
        d = VirtualDriver(echo=False)
        s = Scheduler(d, min_interval=0.01)
        task = asyncio.create_task(s.run())
        s.submit(Message(grid=render_text("TOUCHDOWN").grid, priority=95, hold_seconds=60, hold_priority=60,
                         frames=[(render_text("GREEN").grid, {"strategy": "column"})], frame_gap=0.01))
        await asyncio.sleep(0.1)
        s.submit(Message(grid=render_text("FACT").grid, priority=10))
        s.submit(Message(grid=render_text("7-0").grid, priority=70))
        await asyncio.sleep(0.1)
        task.cancel()
        return d
    d = asyncio.run(go())
    shown = [grid_to_text(g) for g in d.writes]
    assert shown[:3] == ["GREEN", "TOUCHDOWN", "7-0"] and "FACT" not in shown[:3]
    assert d.transitions[0] == {"strategy": "column"}


def test_heart_board():
    try:
        charset.configure(heart_board=True)
        assert grid_to_text(render_lines(["28°"]).grid) == "28"
        assert "♥" in to_ascii(render_lines(["I {heart} PHILLY"]).grid)
        assert "°" not in to_ascii(render_lines(["28°"]).grid)
    finally:
        charset.configure(False)


def test_upcoming_games_show_the_time_everywhere():
    p = FakeNFL()
    p.week = [event("9", "2026-12-07T01:20Z", "pre", a=("WSH", "Commanders", "28"), b=("NYG", "Giants", "19"))]
    for _ in range(3):
        out = txt(p.run())
        if "THIS WEEK" in out:
            break
    flat = " ".join(out.split())
    assert "WSH @ NYG SUN 7:20P" in flat and "PHI @ DAL SUN 3:25P" in flat   # abbreviations when names don't fit
    h = asyncio.run(p.headline())
    assert h == ("next", 5, "EAGLES @ DAL", "SUN 3:25P")
