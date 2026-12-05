import asyncio
import datetime as dt
import os
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.plugins.calendar import Event
from vbhub.plugins.morning import MorningPlugin, fit
from vbhub.render import cell_len, grid_to_text, to_ascii
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


class Peer:
    def __init__(self, **methods):
        for k, v in methods.items():
            async def f(*a, _v=v, **kw):
                if isinstance(_v, Exception):
                    raise _v
                return _v
            setattr(self, k, f)


def ev(name, h=None, m=0, day=dt.date(2026, 12, 1)):
    if h is None:
        return Event(name, name, dt.datetime.combine(day, dt.time(0), tzinfo=TZ), True)
    return Event(name, name, dt.datetime.combine(day, dt.time(h, m), tzinfo=TZ), False)


class FakeMorning(MorningPlugin):
    def __init__(self, now, **peers):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.clock, self.peers = now, peers

    def now(self):
        return self.clock

    def run(self):
        return to_ascii(asyncio.run(self.build()))


WEATHER = Peer(summary={"temp": 18, "cond": "LT SNOW", "hi": 24, "lo": 9, "precip": 60})
NOW = dt.datetime(2026, 12, 1, 7, 5, tzinfo=TZ)


def test_full_morning_screen():
    m = FakeMorning(NOW, weather=WEATHER,
                    calendar=Peer(day_events=[ev("Dentist", 9, 30), ev("Alex practice", 16)]),
                    trip=Peer(morning_lines=[("countdown", 17, "EUROPE TRIP")]),
                    countdown=Peer(upcoming=[(40, "Alex birthday")]),
                    nfl=Peer(headline=("result", None, "EAGLES WON 24-17")))
    lines = m.run().splitlines()[1:-1]
    assert lines[0].startswith("|█ GOOD MORNING") and lines[0].endswith("DEC 1|")
    assert lines[1].startswith("|18° LT SNOW") and lines[1].endswith("24/9|")
    assert "9:30A DENTIST" in lines[2] and "4P ALEX PRACTICE" in lines[3]
    assert "EAGLES WON 24-17" in lines[4]
    assert lines[5].startswith("|EUROPE TRIP") and lines[5].endswith("17 DAYS|")   # nearest countdown wins


def test_busy_day_keeps_room_for_highlights():
    many = [ev(f"Meeting {i}", 9 + i) for i in range(5)]
    m = FakeMorning(NOW, weather=WEATHER, calendar=Peer(day_events=many),
                    nfl=Peer(headline=("today", None, "EAGLES @ DAL 3:25P")),
                    trip=Peer(morning_lines=[("countdown", 1, "EUROPE TRIP")]))
    text = grid_to_text(asyncio.run(m.build()))
    assert "EAGLES @ DAL 3:25P" in text and "MEETING 0" in text
    assert text.count("MEETING") == 2 and "EUROPE TRIP" in text and "TOMORROW" in text


def test_quiet_day_and_failures_are_skipped():
    m = FakeMorning(NOW, weather=Peer(summary=RuntimeError("api down")), calendar=Peer(day_events=[]),
                    nfl=Peer(headline=("next", 12, "EAGLES VS WSH")))      # >7 days: not mentioned
    text = grid_to_text(asyncio.run(m.build()))
    assert "GOOD MORNING" in text and "CALENDAR IS CLEAR" in text
    assert "SNOW" not in text and "WSH" not in text


def test_during_trip_and_game_week():
    m = FakeMorning(dt.datetime(2026, 12, 19, 8, tzinfo=TZ),
                    trip=Peer(morning_lines=[("during", None, "DAY 2: PARIS")]),
                    nfl=Peer(headline=("next", 3, "EAGLES VS WSH")))
    text = grid_to_text(asyncio.run(m.build()))
    assert "DAY 2: PARIS" in text and "EAGLES VS WSH" in text and "3 DAYS" in text


def test_greeting_follows_the_clock_for_show_now():
    m = FakeMorning(dt.datetime(2026, 12, 1, 19, tzinfo=TZ))
    assert "GOOD EVENING" in m.run()


def test_fit_keeps_the_right_side():
    row = fit("A VERY LONG COUNTDOWN NAME HERE", "12 DAYS")
    assert cell_len(row) == 22 and row.endswith("12 DAYS")


def test_wake_moment_once_at_end_of_quiet_hours():
    os.environ["VBHUB_QUIET_HOURS"] = "22:00-07:00"
    try:
        m = FakeMorning(dt.datetime(2026, 12, 1, 6, 59, tzinfo=TZ), weather=WEATHER)
        assert asyncio.run(m.watch()) is None
        m.clock = dt.datetime(2026, 12, 1, 7, 0, 30, tzinfo=TZ)
        msg = asyncio.run(m.watch())
        assert msg.hold_seconds == 900 and msg.bypass_quiet and msg.transition["strategy"] == "column"
        assert asyncio.run(m.watch()) is None                      # once a day
        m.clock = dt.datetime(2026, 12, 2, 10, tzinfo=TZ)            # missed the window: no late surprise
        assert asyncio.run(m.watch()) is None
        m.days = ["sat", "sun"]
        m.clock = dt.datetime(2026, 12, 3, 7, 1, tzinfo=TZ)          # Thursday, weekends only
        assert asyncio.run(m.watch()) is None
    finally:
        os.environ.pop("VBHUB_QUIET_HOURS", None)


def test_morning_summary_adds_sun_when_theres_room():
    class Sky:
        async def morning_lines(self, today):
            return ["SUN 7:38A        4:32P"]
    m = MorningPlugin(Settings(), None)
    m.peers = {"sky": Sky()}
    assert "SUN 7:38A" in grid_to_text(asyncio.run(m.build()))
