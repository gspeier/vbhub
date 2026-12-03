"""Yankees, stocks, smoker, trip."""
import asyncio
import datetime as dt
import json
import time

from vbhub.config import Settings
from vbhub.plugins.mlb import MLBPlugin, live_grid, parse_mlb_game
from vbhub.plugins.smoker import SmokerPlugin
from vbhub.plugins.stocks import StocksPlugin, market_state, quote_row
from vbhub.plugins.trip import TripPlugin
from vbhub.render import grid_to_text, render_lines, to_ascii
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
        self.now = dt.datetime(2027, 4, 10, 20, tzinfo=UTC)
        self.game = mgame(1, "2027-04-10T23:05:00Z", "Preview")
        self.pbp = {"allPlays": [], "scoringPlays": []}

    def _now(self):
        return self.now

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
    p2.now = dt.datetime(2027, 3, 1, 18, tzinfo=UTC)              # offseason: opening-day countdown
    assert "DAYS UNTIL" in to_ascii(p2.b())
    st = to_ascii(p2.b())
    assert "AL EAST" in st and "W-L  GB" in st
    assert "|YANKEES       8-2    -|" in st and "|BLUE JAYS     2-8  6.0|" in st


def test_mlb_postponed_is_ignored():
    p = FakeMLB()
    p.game = mgame(1, "2027-04-10T23:05:00Z", "Final", detailed="Postponed")
    assert p.w() is None


# ---------------------------------------------------------------- stocks ----
def test_stock_rows_and_market_state():
    assert market_state(dt.datetime(2026, 12, 1, 15, tzinfo=UTC)) == "OPEN"          # 10am ET Tue
    assert market_state(dt.datetime(2026, 12, 1, 13, tzinfo=UTC)) == "PRE-MKT"
    assert market_state(dt.datetime(2026, 12, 5, 15, tzinfo=UTC)) == "CLOSED"        # Saturday
    row = to_ascii(render_lines([quote_row("SPY", 598.12, 0.84)]).grid).splitlines()[3]
    assert row.startswith("|SPY") and row.endswith("598.12 █+0.8%|")
    assert "12,346" in quote_row("BRK", 12345.6, -1.2)


def test_stocks_needs_key():
    p = StocksPlugin(Settings(), None)
    try:
        asyncio.run(p.build())
        assert False
    except ValueError as e:
        assert "FINNHUB" in str(e)


# ---------------------------------------------------------------- smoker ----
def test_smoker_push_ready_once_and_screen():
    p = SmokerPlugin(Settings(), None, Store(":memory:"))
    ev = lambda **kw: asyncio.run(p.handle_event(kw))
    assert asyncio.run(p.build()) is None
    assert ev(pit=251, probes=[{"name": "Brisket", "temp": 165, "target": 203}]) is None
    screen = to_ascii(asyncio.run(p.build()))
    assert "SMOKER" in screen and "PIT 251" in screen and "BRISKET" in screen and "165/203" in screen
    m = ev(pit=250, probes=[{"name": "Brisket", "temp": 203.4, "target": 203}])
    assert m.priority == 95 and "BRISKET IS READY!" in grid_to_text(m.frames[0][0])
    assert ev(pit=250, probes=[{"name": "Brisket", "temp": 204, "target": 203}]) is None


def test_smoker_pit_alert_needs_three_bad_readings():
    p = SmokerPlugin(Settings(), None, Store(":memory:"))
    outs = [asyncio.run(p.handle_event({"pit": 180, "probes": []})) for _ in range(3)]
    assert outs[0] is None and outs[1] is None and "PIT TOO COLD" in txt(outs[2])


# ------------------------------------------------------------------ trip ----
from vbhub.plugins.trip import city_from_location, extract_trips
from zoneinfo import ZoneInfo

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


class FakeTrip(TripPlugin):
    def __init__(self, today, ics=EUROPE_ICS):
        super().__init__(Settings(tz="America/Chicago"), None, Store(":memory:"))
        self.today, self.ics = today, ics

    def _today(self):
        return self.today

    async def _texts(self):
        return [self.ics]

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        if "geocoding" in url:
            return {"results": [{"latitude": 48.85, "longitude": 2.35, "timezone": "Europe/Paris",
                                 "country_code": "FR", "country": "France"}]}
        return {"current": {"temperature_2m": 41.2, "weather_code": 61}}

    def b(self):
        return asyncio.run(self.build())


def test_trip_phases():
    p = FakeTrip(dt.date(2026, 12, 1))
    assert "DAYS UNTIL" in to_ascii(p.b())
    route = txt(p.b())
    assert "DEC 18" in route and "MILAN" in route and "VENEZIA" in route and "TURIN" in route
    p.today, p._i = dt.date(2026, 12, 19), 0
    here = txt(p.b())
    assert "WE'RE IN PARIS" in here and "41° LT RAIN" in here and "DAY 3 OF 11" in here
    p.b()
    nxt = txt(p.b())
    assert "WHAT'S NEXT" in nxt and "MILAN" in nxt and "IN 2 DAYS" in nxt and "HOME IN 8 DAYS" in nxt
    p.today, p._i = dt.date(2026, 12, 17), 0
    flight = txt(p.b())
    assert "FLYING TODAY" in flight and "DL 170" in flight and "MSP TO CDG" in flight and "DEPARTS 4:05P" in flight
    p.today, p._i = dt.date(2026, 12, 27), 0
    home_flight = txt(p.b())
    assert "AF 64" in home_flight and "TO MINNEAPOLIS" in home_flight and "DEPARTS 10:30A" in home_flight
    p.today = dt.date(2027, 2, 1)
    assert p.b() is None
    assert asyncio.run(p.morning_lines(dt.date(2026, 12, 1))) == [("countdown", 16, "EUROPE TRIP")]


def test_trip_without_stops_still_counts_down():
    ics = EUROPE_ICS.split("BEGIN:VEVENT\nUID:s1")[0] + "END:VCALENDAR\n"
    p = FakeTrip(dt.date(2026, 12, 1), ics)
    assert "DAYS UNTIL" in to_ascii(p.b()) and "DAYS UNTIL" in to_ascii(p.b())
    p.today = dt.date(2026, 12, 20)
    assert "DAY 4 OF 11" in txt(p.b())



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



# ------------------------------------------------------------- FireBoard ----
import httpx
from vbhub.plugins.smoker import describe, parse_fireboard, parse_label

TWO_FIREBOARDS = [
    {"title": "Yoder", "uuid": "a1",
     "channels": [{"channel": 1, "channel_label": "Pit"}, {"channel": 2, "channel_label": "Brisket 203"},
                  {"channel": 3, "channel_label": "Channel 3"}],
     "latest_temps": [{"channel": 1, "temp": 251.2, "degreetype": 2}, {"channel": 2, "temp": 165.4, "degreetype": 2},
                      {"channel": 3, "temp": 41.0, "degreetype": 2}]},
    {"title": "Kitchen", "uuid": "b2",
     "channels": [{"channel": 1, "channel_label": "Chicken", "alerts": [{"temp_max": 165}]},
                  {"channel": 2, "channel_label": "Oven"}],
     "latest_temps": [{"channel": 1, "temp": 60.0, "degreetype": 1}, {"channel": 2, "temp": 176.7, "degreetype": 1}]},
    {"title": "Spare", "uuid": "c3", "channels": [{"channel": 1, "channel_label": "Pit"}], "latest_temps": []},
]


def test_label_conventions():
    assert parse_label("Brisket 203", 2) == ("BRISKET", 203.0, False)
    assert parse_label("Pork butt: 195°F", 3) == ("PORK BUTT", 195.0, False)
    assert parse_label("Pit", 1) == ("PIT", None, True)
    assert parse_label("Ambient 250", 1) == ("AMBIENT", None, True)          # a pit's number isn't a target
    assert parse_label("Channel 4", 4) == ("PROBE 4", None, False)
    assert parse_label(None, 5) == ("PROBE 5", None, False)


def test_two_fireboards_stay_separate():
    devs = parse_fireboard(TWO_FIREBOARDS)
    assert set(devs) == {"YODER", "KITCHEN"}                                 # Spare isn't reporting
    y, k = devs["YODER"], devs["KITCHEN"]
    assert round(y["pit"]) == 251 and [(p["name"], p["target"]) for p in y["probes"]] == [("BRISKET", 203.0), ("PROBE 3", None)]
    assert round(k["pit"]) == 350                                            # 176.7 C -> F
    assert k["probes"][0]["name"] == "CHICKEN" and k["probes"][0]["target"] == 165   # from the app's alert setting
    assert "channel 2: \"Brisket 203\" -> probe BRISKET, target 203°" in "\n".join(describe(TWO_FIREBOARDS))


class FakeFireBoard(SmokerPlugin):
    def __init__(self, devices, monkeypatch, ranges=""):
        monkeypatch.setenv("VBHUB_SMOKER_SOURCE", "fireboard")
        monkeypatch.setenv("VBHUB_FIREBOARD_TOKEN", "tok")
        monkeypatch.setenv("VBHUB_SMOKER_PIT_RANGES", ranges)
        super().__init__(Settings(), None, Store(":memory:"))
        self.calls, self.devices_json = [], devices

        def handler(req):
            self.calls.append(req.headers.get("authorization"))
            return httpx.Response(200, json=self.devices_json)
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_fireboard_rotation_and_polling(monkeypatch):
    p = FakeFireBoard(TWO_FIREBOARDS, monkeypatch)
    assert p.next_sleep() == 300                                             # nothing cooking yet
    asyncio.run(p.watch())
    assert p.calls == ["Token tok"] and p.next_sleep() == 60                  # one call covers both FireBoards
    screens = [to_ascii(asyncio.run(p.build())) for _ in range(2)]
    assert any("YODER" in s and "PIT 251" in s and "165/203" in s for s in screens)
    assert any("KITCHEN" in s and "CHICKEN" in s for s in screens)
    assert 60 / p.next_sleep() * 5 <= 17                                     # within FireBoard's 17 calls / 5 min


def test_fireboard_ready_and_per_device_pit_ranges(monkeypatch):
    devs = [dict(TWO_FIREBOARDS[0], latest_temps=[{"channel": 1, "temp": 251, "degreetype": 2},
                                                  {"channel": 2, "temp": 203.5, "degreetype": 2}]),
            TWO_FIREBOARDS[1]]
    p = FakeFireBoard(devs, monkeypatch, ranges="Kitchen:300-450")
    m = asyncio.run(p.watch())
    assert "BRISKET IS READY!" in grid_to_text(m.frames[0][0]) and "YODER" in grid_to_text(m.grid)
    # the Kitchen oven at 350 is fine under its own range, so no pit alerts over three polls
    for _ in range(3):
        assert asyncio.run(p.watch()) is None


# The shape of a real account: an unnamed FireBoard, a Spark, and a Yoder with a fan channel 0.
REAL_ACCOUNT = [
    {"title": "FireBoard", "channels": [{"channel": 0, "channel_label": "Channel (null)"},
                                        {"channel": 1, "channel_label": "Channel 1", "temp_max": 200}],
     "latest_temps": [{"channel": 0, "temp": 0, "degreetype": 2}, {"channel": 1, "temp": 120, "degreetype": 2}]},
    {"title": "Spark", "channels": [{"channel": 1, "channel_label": "Instant Probe"}],
     "latest_temps": [{"channel": 1, "temp": 140, "degreetype": 2}]},
    {"title": "Yoder 640s", "channels": [{"channel": 0, "channel_label": "Channel (null)"},
                                         {"channel": 1, "channel_label": "Pit"},
                                         {"channel": 2, "channel_label": "Probe 1", "temp_max": 150},
                                         {"channel": 3, "channel_label": "Pork Shoulder 195"}],
     "latest_temps": [{"channel": 0, "temp": 0, "degreetype": 2}, {"channel": 1, "temp": 240, "degreetype": 2},
                      {"channel": 2, "temp": 100, "degreetype": 2}, {"channel": 3, "temp": 150, "degreetype": 2}]},
]


def test_real_account_shape():
    devs = parse_fireboard(REAL_ACCOUNT)
    assert set(devs) == {"FIREBOARD", "YODER 640S"}                        # Spark ignored by default
    assert [p["name"] for p in devs["FIREBOARD"]["probes"]] == ["PROBE 1"]  # fan channel 0 skipped
    y = devs["YODER 640S"]
    assert y["pit"] == 240
    assert [(p["name"], p["target"]) for p in y["probes"]] == [("PROBE 1", 150.0), ("PORK", 195.0)]
    assert set(parse_fireboard(REAL_ACCOUNT, ignore=[])) == {"FIREBOARD", "SPARK", "YODER 640S"}
    listing = "\n".join(describe(REAL_ACCOUNT))
    assert "(null)" not in listing and "Spark: ignored" in listing and "INSTANT PROB" not in listing


# -------------------------------------------------------------- portfolio ----
import pytest
from vbhub.plugins.stocks import parse_portfolio, portfolio_change

HOLDINGS = "AAPL:50,MSFT:20,NVDA:30,AMZN:15,GOOGL:25,META:10,TSLA:8,JPM:40,V:12,COST:5"
QUOTES = {"SPY": (598.12, 595.0), "QQQ": (510.0, 512.0), "DIA": (440.0, 439.0),
          "AAPL": (230.0, 228.0), "MSFT": (420.0, 421.0), "NVDA": (140.0, 135.0), "AMZN": (210.0, 209.0),
          "GOOGL": (175.0, 176.0), "META": (590.0, 585.0), "TSLA": (340.0, 352.0), "JPM": (245.0, 244.0),
          "V": (310.0, 310.0), "COST": (920.0, 915.0)}


class FakeStocks(StocksPlugin):
    def __init__(self, monkeypatch, portfolio=HOLDINGS):
        monkeypatch.setenv("VBHUB_FINNHUB_KEY", "k")
        monkeypatch.setenv("VBHUB_PORTFOLIO", portfolio)
        super().__init__(Settings(), None)
        self.calls = []

    def _now(self):
        return dt.datetime(2026, 12, 1, 16, tzinfo=UTC)                 # Tuesday, market open

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(params["symbol"])
        c, pc = QUOTES[params["symbol"]]
        return {"c": c, "pc": pc, "dp": (c - pc) / pc * 100, "t": 1764604800}


def test_parse_portfolio():
    assert parse_portfolio("aapl:50, MSFT:20.5,bad,X:0,Y:-3, AAPL:5") == {"AAPL": 55.0, "MSFT": 20.5}
    assert len(parse_portfolio(HOLDINGS)) == 10


def test_portfolio_change_is_value_weighted():
    q = {"A": {"c": 110, "pc": 100}, "B": {"c": 90, "pc": 100}}
    assert portfolio_change({"A": 3, "B": 1}, q) == pytest.approx(5.0)   # +30 -10 on 400


def test_portfolio_screens_rotate_and_show_no_dollars(monkeypatch):
    p = FakeStocks(monkeypatch)
    screens = [to_ascii(asyncio.run(p.build())) for _ in range(4)]
    assert "MARKETS" in screens[0]
    port = screens[1]
    assert "MY PORTFOLIO" in port and "TODAY" in port and "BEST  NVDA" in port and "WORST TSLA" in port
    assert "$" not in port and "16," not in port and "11," not in port     # percentages only, never balances
    assert "HOLDINGS 1/2" in screens[2] and "AAPL" in screens[2] and "HOLDINGS 2/2" in screens[3] and "COST" in screens[3]
    assert len(set(p.calls)) == 13                                     # each symbol fetched, SPY etc. included


def test_no_portfolio_means_markets_only(monkeypatch):
    p = FakeStocks(monkeypatch, portfolio="")
    assert all("MARKETS" in to_ascii(asyncio.run(p.build())) for _ in range(3))
