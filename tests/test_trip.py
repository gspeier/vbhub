"""Trip mode from the family calendar."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.plugins.trip import TripPlugin, city_from_location, extract_trips
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store


def txt(out):
    return grid_to_text(out.grid if isinstance(out, Message) else out)


CT = ZoneInfo("America/Chicago")


EUROPE_ICS = r"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:test
BEGIN:VEVENT
UID:t1
DTSTART;VALUE=DATE:20261217
DTEND;VALUE=DATE:20261228
SUMMARY:Europe trip #trip
END:VEVENT
BEGIN:VEVENT
UID:s1
DTSTART;VALUE=DATE:20261218
DTEND;VALUE=DATE:20261221
SUMMARY:Paris #stay
END:VEVENT
BEGIN:VEVENT
UID:s2
DTSTART;VALUE=DATE:20261221
DTEND;VALUE=DATE:20261222
SUMMARY:Milan
LOCATION:Milan\, Italy
END:VEVENT
BEGIN:VEVENT
UID:s3
DTSTART;VALUE=DATE:20261222
DTEND;VALUE=DATE:20261223
SUMMARY:Stay at Hotel Danieli
LOCATION:Riva degli Schiavoni 4196\, 30122 Venezia VE\, Italy
END:VEVENT
BEGIN:VEVENT
UID:s4
DTSTART;VALUE=DATE:20261223
DTEND;VALUE=DATE:20261225
SUMMARY:Turin #stay
END:VEVENT
BEGIN:VEVENT
UID:s5
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261228
SUMMARY:Back in Paris
LOCATION:Paris\, France
END:VEVENT
BEGIN:VEVENT
UID:f1
DTSTART;TZID=America/Chicago:20261217T160500
DTEND;TZID=America/Chicago:20261218T070000
SUMMARY:DL 170 MSP-CDG
END:VEVENT
BEGIN:VEVENT
UID:f2
DTSTART;TZID=Europe/Paris:20261227T103000
DTEND;TZID=Europe/Paris:20261227T130000
SUMMARY:Flight to Minneapolis (AF 64)
END:VEVENT
BEGIN:VEVENT
UID:x1
DTSTART;TZID=Europe/Paris:20261219T200000
DTEND;TZID=Europe/Paris:20261219T220000
SUMMARY:Dinner
LOCATION:Le Comptoir\, 9 Carrefour de l'Odeon\, 75006 Paris\, France
END:VEVENT
BEGIN:VEVENT
UID:x2
DTSTART;VALUE=DATE:20261222
SUMMARY:School holiday
END:VEVENT
BEGIN:VEVENT
UID:x3
DTSTART;VALUE=DATE:20261220
DTEND;VALUE=DATE:20261221
SUMMARY:Surprise for Mom #private
LOCATION:Paris\, France
END:VEVENT
END:VCALENDAR
"""


class FakeTrip(TripPlugin):
    def __init__(self, today, ics=EUROPE_ICS):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.day, self.ics = today, ics

    def today(self):
        return self.day

    async def _texts(self):
        return [self.ics]

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        if "geocoding" in url:
            return {"results": [{"latitude": 48.85, "longitude": 2.35, "timezone": "Europe/Paris",
                                 "country_code": "FR", "country": "France"}]}
        return {"current": {"temperature_2m": 41.2, "weather_code": 61}}

    def b(self):
        return asyncio.run(self.build())


# ------------------------------------------------------- overlapping trips ----
OVERLAP_ICS = EUROPE_ICS.replace("END:VCALENDAR", r"""BEGIN:VEVENT
UID:k1
DTSTART;VALUE=DATE:20261219
DTEND;VALUE=DATE:20261223
SUMMARY:Alex Chicago #trip #alex
END:VEVENT
BEGIN:VEVENT
UID:k2
DTSTART;VALUE=DATE:20261219
DTEND;VALUE=DATE:20261223
SUMMARY:Chicago #stay #alex
END:VEVENT
BEGIN:VEVENT
UID:k3
DTSTART;TZID=America/Chicago:20261219T090000
DTEND;TZID=America/Chicago:20261219T103000
SUMMARY:AA 1234 MSP-ORD #alex
END:VEVENT
BEGIN:VEVENT
UID:k4
DTSTART;VALUE=DATE:20261220
DTEND;VALUE=DATE:20261221
SUMMARY:Ski trip #trip
END:VEVENT
END:VCALENDAR""")


def test_city_from_location():
    assert city_from_location("Riva degli Schiavoni 4196, 30122 Venezia VE, Italy") == ("Venezia", "Italy")
    assert city_from_location("Milan, Italy") == ("Milan", "Italy")
    assert city_from_location("233 S Wacker Dr, Chicago, IL 60606, USA") == ("Chicago", "USA")
    assert city_from_location("Kyoto") == ("Kyoto", "")


def test_trip_from_calendar():
    [t] = extract_trips([EUROPE_ICS], dt.date(2026, 12, 1), dt.date(2027, 6, 1), CT)
    assert t["name"] == "Europe trip" and t["start"] == "2026-12-17" and t["end"] == "2026-12-27"
    assert [(l["city"], l["arrive"], l["depart"]) for l in t["legs"]] == [
        ("Paris", "2026-12-18", "2026-12-21"), ("Milan", "2026-12-21", "2026-12-22"),
        ("Venezia", "2026-12-22", "2026-12-23"), ("Turin", "2026-12-23", "2026-12-24"),   # trimmed: next stop starts the 24th
        ("Paris", "2026-12-24", "2026-12-28")]
    assert t["flights"] == [
        {"date": "2026-12-17", "number": "DL 170", "from": "MSP", "to": "CDG", "depart": "4:05P"},
        {"date": "2026-12-27", "number": "AF 64", "from": "", "to": "MINNEAPOLIS", "depart": "10:30A"}]   # Paris time


def test_trip_phases():
    p = FakeTrip(dt.date(2026, 12, 1))
    assert "DAYS UNTIL" in to_ascii(p.b())
    route = txt(p.b())
    assert "DEC 18" in route and "MILAN" in route and "VENEZIA" in route and "TURIN" in route
    p.day, p._turn = dt.date(2026, 12, 19), 0
    here = txt(p.b())
    assert "WE'RE IN PARIS" in here and "41° LT RAIN" in here and "DAY 3 OF 11" in here
    p.b()
    nxt = txt(p.b())
    assert "WHAT'S NEXT" in nxt and "MILAN" in nxt and "IN 2 DAYS" in nxt and "HOME IN 8 DAYS" in nxt
    p.day, p._turn = dt.date(2026, 12, 17), 0
    flight = txt(p.b())
    assert "FLYING TODAY" in flight and "DL 170" in flight and "MSP TO CDG" in flight and "DEPARTS 4:05P" in flight
    p.day, p._turn = dt.date(2026, 12, 27), 0
    home_flight = txt(p.b())
    assert "AF 64" in home_flight and "TO MINNEAPOLIS" in home_flight and "DEPARTS 10:30A" in home_flight
    p.day = dt.date(2027, 2, 1)
    assert p.b() is None
    assert asyncio.run(p.morning_lines(dt.date(2026, 12, 1))) == [("countdown", 16, "EUROPE TRIP")]


def test_trip_without_stops_still_counts_down():
    ics = EUROPE_ICS.split("BEGIN:VEVENT\nUID:s1")[0] + "END:VCALENDAR\n"
    p = FakeTrip(dt.date(2026, 12, 1), ics)
    assert "DAYS UNTIL" in to_ascii(p.b()) and "DAYS UNTIL" in to_ascii(p.b())
    p.day = dt.date(2026, 12, 20)
    assert "DAY 4 OF 11" in txt(p.b())


def test_overlapping_trips_get_their_own_stops_and_flights():
    trips = {t["name"]: t for t in extract_trips([OVERLAP_ICS], dt.date(2026, 12, 1), dt.date(2027, 6, 1), CT)}
    assert set(trips) == {"Europe trip", "Alex Chicago", "Ski trip"}
    alex = trips["Alex Chicago"]
    assert [l["city"] for l in alex["legs"]] == ["Chicago"] and [f["number"] for f in alex["flights"]] == ["AA 1234"]
    europe = trips["Europe trip"]
    assert "Chicago" not in [l["city"] for l in europe["legs"]]
    assert "AA 1234" not in [f["number"] for f in europe["flights"]]
    assert "Paris" in [l["city"] for l in europe["legs"]]
    # stops belong to the trip(s) under way on the day they start: Paris (from the 18th) isn't the ski trip's
    assert trips["Ski trip"]["legs"] == []


def test_screens_rotate_through_all_trips_with_labels():
    p = FakeTrip(dt.date(2026, 12, 19), OVERLAP_ICS)
    shown = [txt(p.b()) for _ in range(6)]
    assert any("ALEX CHICAGO" in s for s in shown) and any("EUROPE TRIP" in s for s in shown)
    assert any("FLYING TODAY" in s and "AA 1234" in s for s in shown)    # Alex's flight day
    assert not any("WE'RE IN" in s for s in shown)                         # labeled by trip instead


def test_morning_lines_cover_every_trip():
    p = FakeTrip(dt.date(2026, 12, 20), OVERLAP_ICS)
    lines = asyncio.run(p.morning_lines(dt.date(2026, 12, 20)))
    during = [t for k, _, t in lines if k == "during"]
    assert during == ["EUROPE TRIP DAY 4", "ALEX CHICAGO DAY 2", "SKI TRIP DAY 1"]
    from vbhub.render import cell_len
    assert all(cell_len("{blue} " + t) <= 22 for t in during)


def test_single_trip_unchanged():
    p = FakeTrip(dt.date(2026, 12, 19))
    assert "WE'RE IN PARIS" in txt(p.b())
    assert asyncio.run(p.morning_lines(dt.date(2026, 12, 19))) == [("during", None, "DAY 3: PARIS")]


def test_two_upcoming_trips_both_count_down():
    ics = OVERLAP_ICS
    p = FakeTrip(dt.date(2026, 12, 10), ics)
    names = " ".join(to_ascii(p.b()) for _ in range(6))
    assert "EUROPE" in names and "ALEX" in names and "SKI" in names
