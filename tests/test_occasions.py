import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from vbhub.config import Settings
from vbhub.plugins.occasions import OccasionsPlugin, ordinal, theme
from vbhub.render import cell_len, grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")
ICS = r"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:test
BEGIN:VEVENT
UID:b1
DTSTART;VALUE=DATE:20080315
SUMMARY:Alex's birthday #birthday
DESCRIPTION:born 2008
RRULE:FREQ=YEARLY
END:VEVENT
BEGIN:VEVENT
UID:a1
DTSTART;VALUE=DATE:20010609
SUMMARY:Pat & Jordan anniversary #anniversary
DESCRIPTION:married 2001
RRULE:FREQ=YEARLY
END:VEVENT
BEGIN:VEVENT
UID:h1
DTSTART;VALUE=DATE:20261225
SUMMARY:Christmas #holiday
END:VEVENT
BEGIN:VEVENT
UID:h2
DTSTART;VALUE=DATE:20261031
SUMMARY:Halloween #holiday
END:VEVENT
BEGIN:VEVENT
UID:al1
DTSTART;TZID=America/Chicago:20261217T140000
SUMMARY:Leave for the airport #alert30
END:VEVENT
BEGIN:VEVENT
UID:al2
DTSTART;VALUE=DATE:20261208
SUMMARY:Trash day #alert
END:VEVENT
BEGIN:VEVENT
UID:p1
DTSTART;VALUE=DATE:20260316
SUMMARY:Surprise party for Alex #birthday #private
RRULE:FREQ=YEARLY
END:VEVENT
END:VCALENDAR
"""


class Fake(OccasionsPlugin):
    def __init__(self, now):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.clock = now

    def now(self):
        return self.clock

    async def _texts(self):
        return [ICS]

    def b(self):
        return asyncio.run(self.build())

    def w(self):
        return asyncio.run(self.watch())


def at(y, mo, d, h=12, mi=0):
    return dt.datetime(y, mo, d, h, mi, tzinfo=TZ)


@pytest.fixture(autouse=True)
def quiet_hours(monkeypatch):
    monkeypatch.setenv("VBHUB_QUIET_HOURS", "22:00-07:00")
    monkeypatch.setenv("VBHUB_HOLIDAYS_ICS_URL", "")        # tests below turn the Google feed on


def test_birthday_day_and_countdown():
    p = Fake(at(2027, 3, 15))
    text = to_ascii(p.b())
    assert "HAPPY BIRTHDAY" in text and "ALEX!" in text and "ALEX TURNS 19!" in text
    assert "SURPRISE" not in text                                    # #private wins
    p.clock = at(2027, 3, 12)
    cd = to_ascii(p.b())
    assert "DAYS UNTIL" in cd and "ALEX'S" in cd and "BIRTHDAY" in cd
    p.clock = at(2027, 3, 1)                                           # more than a week out
    assert p.b() is None


def test_anniversary_and_holidays():
    p = Fake(at(2027, 6, 9))
    t = grid_to_text(p.b())
    assert "HAPPY 26TH" in t and "ANNIVERSARY" in t and "PAT & JORDAN" in t
    xmas = Fake(at(2026, 12, 25)).b()
    assert "MERRY CHRISTMAS!" in grid_to_text(xmas)
    assert xmas[0][0] == 63 and xmas[0][1] == 66                     # red and green border
    hw = Fake(at(2026, 10, 31)).b()
    assert "HAPPY HALLOWEEN!" in grid_to_text(hw) and hw[0][0] == 64  # orange
    cd = to_ascii(Fake(at(2026, 12, 20)).b())
    assert "DAYS UNTIL" in cd and "CHRISTMAS" in cd


def test_morning_lines_fit():
    p = Fake(at(2027, 3, 15))
    [line] = asyncio.run(p.today_lines(dt.date(2027, 3, 15)))
    assert line == "{violet} HAPPY BDAY ALEX!" and cell_len(line) <= 22
    [x] = asyncio.run(p.today_lines(dt.date(2026, 12, 25)))
    assert "MERRY CHRISTMAS!" in x and cell_len(x) <= 22


def test_celebration_effect_once_after_morning_summary():
    p = Fake(at(2027, 3, 15, 7, 5))
    assert p.w() is None                                             # morning summary's turn
    p.clock = at(2027, 3, 15, 7, 20)
    m = p.w()
    assert isinstance(m, Message) and m.frames and "HAPPY BIRTHDAY" in grid_to_text(m.grid)
    assert p.w() is None                                             # once a day
    p2 = Fake(at(2027, 3, 15, 23))                                   # quiet hours: no celebration
    assert p2.w() is None


def test_timed_alert_with_lead_time():
    p = Fake(at(2026, 12, 17, 13, 25))
    assert p.w() is None                                             # 35 min before: not yet
    p.clock = at(2026, 12, 17, 13, 30)
    m = p.w()
    t = grid_to_text(m.grid)
    assert m.priority == 100 and "LEAVE FOR THE AIRPORT" in t and "IN 30 MIN" in t
    assert p.w() is None                                             # fires once
    late = Fake(at(2026, 12, 17, 13, 45))                            # 15 min late (hub was down): skip
    assert late.w() is None


def test_all_day_alert_at_wake_and_it_beats_quiet_hours():
    p = Fake(at(2026, 12, 8, 7, 2))
    m = p.w()
    assert "TRASH DAY" in grid_to_text(m.grid) and "TODAY" in grid_to_text(m.grid)
    from vbhub.quiet import QuietHours
    q = QuietHours((dt.time(22), dt.time(7)), TZ)
    assert q.allows(m)                                               # urgent: shows during quiet hours


def test_occasion_helpers():
    assert [ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 25, 101, 111)] == \
        ["1ST", "2ND", "3RD", "4TH", "11TH", "12TH", "13TH", "21ST", "22ND", "25TH", "101ST", "111TH"]
    assert theme("Fourth of July BBQ")[:2] == ("red", "blue")
    assert theme("Grandma's visit")[:2] == ("violet", "yellow")


def test_morning_summary_does_not_claim_clear_calendar_when_it_failed():
    import sys
    sys.path.insert(0, "tests")
    from test_morning import NOW, WEATHER, FakeMorning, Peer
    broken = FakeMorning(NOW, weather=WEATHER, calendar=Peer(day_events=RuntimeError("feed down")))
    assert "CALENDAR IS CLEAR" not in grid_to_text(asyncio.run(broken.build()))
    empty = FakeMorning(NOW, weather=WEATHER, calendar=Peer(day_events=[]))
    assert "CALENDAR IS CLEAR" in grid_to_text(asyncio.run(empty.build()))
    bday = FakeMorning(NOW, weather=WEATHER, calendar=Peer(day_events=[]),
                       occasions=Peer(today_lines=["{violet} HAPPY BDAY ALEX!"]),
                       nfl=Peer(headline=("today", None, "EAGLES @ ARI 3:25P")))
    text = grid_to_text(asyncio.run(bday.build()))
    assert text.index("HAPPY BDAY ALEX!") < text.index("EAGLES")


# ------------------------------------------------- Google's holidays calendar ----
import httpx

GOOGLE = r"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Google Inc//Google Calendar 70.9054//EN
X-WR-CALNAME:Holidays in United States
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261225
UID:20261224_christmaseve@google.com
SUMMARY:Christmas Eve
DESCRIPTION:Observance\nTo hide observances, go to Google Calendar Settings > Holidays in United States
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261225
DTEND;VALUE=DATE:20261226
UID:20261225_christmas@google.com
SUMMARY:Christmas Day
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270101
DTEND;VALUE=DATE:20270102
UID:20270101_newyear@google.com
SUMMARY:New Year's Day
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270202
DTEND;VALUE=DATE:20270203
UID:20270202_groundhog@google.com
SUMMARY:Groundhog Day
DESCRIPTION:Observance
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270314
DTEND;VALUE=DATE:20270315
UID:20270314_dst@google.com
SUMMARY:Daylight Saving Time starts
DESCRIPTION:Observance
END:VEVENT
END:VCALENDAR
"""


def google_fake(monkeypatch, now, exclude="", fail=False):
    monkeypatch.setenv("VBHUB_HOLIDAYS_ICS_URL", "https://calendar.google.com/calendar/ical/x/public/basic.ics")
    monkeypatch.setenv("VBHUB_HOLIDAYS_EXCLUDE", exclude)
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(500) if fail else httpx.Response(200, text=GOOGLE)
    p = Fake(now)
    p.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return p, calls


def test_google_holidays_show_without_tags(monkeypatch):
    p, calls = google_fake(monkeypatch, at(2026, 12, 24))
    assert "MERRY CHRISTMAS EVE!" in grid_to_text(p.b())
    p.clock = at(2026, 12, 28)
    cd = to_ascii(p.b())
    assert "DAYS UNTIL" in cd and "NEW" in cd and "YEAR'S DAY" in cd   # wraps onto two rows
    p.clock = at(2027, 1, 1)
    assert "HAPPY NEW YEAR!" in grid_to_text(p.b())
    assert len(calls) == 1                                         # fetched once a day, not per screen


def test_family_holiday_wins_on_the_same_day(monkeypatch):
    p, _ = google_fake(monkeypatch, at(2026, 12, 25))
    items = asyncio.run(p._upcoming(dt.date(2026, 12, 25)))
    todays = [e.name for e, k in items if e.day == dt.date(2026, 12, 25)]
    assert todays == ["Christmas"]                                 # the family's, not Google's "Christmas Day"


def test_exclude_list(monkeypatch):
    p, _ = google_fake(monkeypatch, at(2027, 1, 28), exclude="Groundhog, daylight saving")
    assert p.b() is None
    p2, _ = google_fake(monkeypatch, at(2027, 1, 28))
    assert "GROUNDHOG" in to_ascii(p2.b())
    p3, _ = google_fake(monkeypatch, at(2027, 3, 14))
    dst = to_ascii(p3.b())
    assert "DAYLIGHT SAVING TIME" in dst and "STARTS" in dst and "HAPPY" not in dst


def test_feed_failure_is_harmless(monkeypatch):
    p, _ = google_fake(monkeypatch, at(2027, 3, 15), fail=True)
    assert "HAPPY BIRTHDAY" in grid_to_text(p.b())                 # family events still work
    p2, _ = google_fake(monkeypatch, at(2026, 12, 24))
    p2.b()
    p2._holiday_text = (0, p2._holiday_text[1])                    # pretend a day passed
    p2.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert "CHRISTMAS EVE" in grid_to_text(p2.b())                 # keeps yesterday's copy


def test_morning_line_for_google_holiday(monkeypatch):
    p, _ = google_fake(monkeypatch, at(2027, 1, 1))
    [line] = asyncio.run(p.today_lines(dt.date(2027, 1, 1)))
    assert "HAPPY NEW YEAR!" in line and cell_len(line) <= 22
