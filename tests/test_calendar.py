"""Calendar agenda, countdowns and milestones."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.plugins.calendar import (
    CountdownPlugin,
    agenda_lines,
    milestone_moment,
    parse_events,
    pick_countdowns,
    time_to_go,
)
from vbhub.render import countdown_grid, grid_to_text, render_lines, to_ascii
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:test
BEGIN:VEVENT
UID:1
DTSTART;VALUE=DATE:20261219
DTEND;VALUE=DATE:20261220
SUMMARY:Europe Trip #countdown
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;TZID=America/Chicago:20261201T093000
DTEND;TZID=America/Chicago:20261201T103000
SUMMARY:Dentist
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART;VALUE=DATE:20260315
SUMMARY:Alex birthday
DESCRIPTION:#countdown
RRULE:FREQ=YEARLY
END:VEVENT
BEGIN:VEVENT
UID:4
DTSTART;TZID=America/Chicago:20261201T150000
SUMMARY:Surprise party #private
END:VEVENT
BEGIN:VEVENT
UID:5
DTSTART;VALUE=DATE:20261201
SUMMARY:School holiday
END:VEVENT
END:VCALENDAR
"""


MILESTONE_ICS = ICS.replace("END:VCALENDAR", """BEGIN:VEVENT
UID:m1
DTSTART;VALUE=DATE:20290331
SUMMARY:Retirement #milestone
END:VEVENT
BEGIN:VEVENT
UID:m2
DTSTART;VALUE=DATE:20310601
SUMMARY:Too far off #milestone
END:VEVENT
END:VCALENDAR""")


class FakeCountdown(CountdownPlugin):
    def __init__(self, today):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.day = today

    def now(self):
        return dt.datetime.combine(self.day, dt.time(12, 0), tzinfo=TZ)     # midday: after the morning summary

    async def _texts(self):
        return [MILESTONE_ICS]


def test_calendar_agenda_and_privacy():
    day = dt.date(2026, 12, 1)
    evs = parse_events([ICS], day, day + dt.timedelta(days=1), TZ)
    rows = agenda_lines(evs, day, "TODAY")
    text = grid_to_text(render_lines(rows).grid)
    assert "TODAY TUE DEC 1" in text and "9:30A DENTIST" in text and "SCHOOL HOLIDAY" in text
    assert "SURPRISE" not in text


def test_countdowns_include_recurring_and_strip_tags():
    today = dt.date(2026, 12, 1)
    evs = parse_events([ICS], today, today + dt.timedelta(days=400), TZ)
    picks = pick_countdowns(evs, today, "#countdown", 3)
    assert [p.name for p in picks] == ["Europe Trip", "Alex birthday"]
    assert picks[1].day == dt.date(2027, 3, 15)


def test_countdown_grid_layouts():
    g = countdown_grid("Europe Trip", 18)
    preview = to_ascii(g)
    assert "EUROPE" in preview and "DAYS" in preview
    assert len(g) == 6 and all(len(r) == 22 for r in g)
    assert "IS TODAY" in grid_to_text(countdown_grid("Europe Trip", 0))
    assert "DAY UNTIL" in grid_to_text(countdown_grid("Party", 1))
    assert grid_to_text(countdown_grid("Retirement", 1500)).startswith("1500 DAYS")


def test_time_to_go():
    t = dt.date(2026, 12, 2)
    assert time_to_go(t, dt.date(2029, 3, 31)) == "2 YRS 3 MOS 29 DAYS"
    assert time_to_go(t, dt.date(2027, 1, 1)) == "30 DAYS"
    assert time_to_go(t, dt.date(2028, 12, 2)) == "2 YRS"
    assert time_to_go(dt.date(2027, 1, 31), dt.date(2027, 3, 1)) == "1 MO 1 DAY"
    assert all(len(time_to_go(t, t + dt.timedelta(days=n))) <= 22 for n in range(1, 1001))


def test_milestone_moments():
    assert [d for d in range(0, 1001) if milestone_moment(d)][:6] == [0, 1, 10, 30, 50, 100]
    assert milestone_moment(1000) and milestone_moment(730) and milestone_moment(365) and milestone_moment(500)
    assert not milestone_moment(999) and not milestone_moment(364)


def test_milestone_starts_1000_days_out_and_rotates_with_countdowns():
    retire = dt.date(2029, 3, 31)
    p = FakeCountdown(retire - dt.timedelta(days=1001))
    assert all("RETIREMENT" not in to_ascii(asyncio.run(p.build()) or [[0] * 22] * 6) for _ in range(3))
    p.day = dt.date(2026, 12, 2)                                     # 850 days out
    screens = [to_ascii(asyncio.run(p.build())) for _ in range(3)]
    ret = [s for s in screens if "RETIREMENT" in s]
    assert ret and "2 YRS 3 MOS 29 DAYS" in ret[0]
    assert any("EUROPE TRIP" in s for s in screens)                    # regular countdowns still rotate
    assert not any("TOO FAR OFF" in s for s in screens)


def test_milestone_in_morning_only_on_round_numbers():
    retire = dt.date(2029, 3, 31)
    p = FakeCountdown(retire - dt.timedelta(days=850))
    assert "Retirement" not in [n for _, n in asyncio.run(p.upcoming(p.day))]
    p.day = retire - dt.timedelta(days=500)
    assert (500, "Retirement") in asyncio.run(p.upcoming(p.day))


def test_milestone_moment_plays_once_with_an_effect():
    retire = dt.date(2029, 3, 31)
    p = FakeCountdown(retire - dt.timedelta(days=500))
    m = asyncio.run(p.watch())
    assert m.frames and "500" not in grid_to_text(m.frames[0][0]) and "RETIREMENT" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None                              # once a day
    p.day = retire - dt.timedelta(days=499)
    assert asyncio.run(p.watch()) is None                              # not a round number
    p.day = retire
    assert "IS TODAY!" in grid_to_text(asyncio.run(p.watch()).grid)
