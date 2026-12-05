import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.flights import (
    FlightsPlugin,
    cheapest,
    delta_one,
    detail_grid,
    itinerary,
    list_grid,
    parse_places,
    qualifies,
)
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

TODAY = dt.date(2026, 12, 3)


def leg(a, b, minutes, airline="Delta", plane="Airbus A330", ext=("Lie-flat seat",)):
    return {"departure_airport": {"id": a}, "arrival_airport": {"id": b}, "duration": minutes,
            "airline": airline, "airplane": plane, "extensions": list(ext)}


FIRST = dict(plane="Boeing 737", ext=("Wi-Fi for a fee",))           # Delta domestic First recliner


def cal(prices):
    return {"prices": [{"outbound_date": d, "return_date": (dt.date.fromisoformat(d) + dt.timedelta(days=7)).isoformat(),
                        "price": p} for d, p in prices]}


SEARCH = {
    "AMS": {"best_flights": [{"price": 3600, "flights": [leg("MSP", "AMS", 500)]}],
            "other_flights": [{"price": 3300, "flights": [leg("MSP", "JFK", 170, **FIRST), leg("JFK", "AMS", 430)]},
                              {"price": 2100, "flights": [leg("MSP", "CDG", 480, airline="Air France")]}],
            "price_insights": {"price_level": "low"}},
    "OGG": {"other_flights": [{"price": 2890, "flights": [leg("MSP", "OGG", 540)]},
                              {"price": 1900, "flights": [leg("MSP", "LAX", 230, **FIRST), leg("LAX", "OGG", 340, **FIRST)]}]},
    "HNL": {"other_flights": [{"price": 1800, "flights": [leg("MSP", "SEA", 220, **FIRST), leg("SEA", "HNL", 360, **FIRST)]}]},
}


class FakeFlights(FlightsPlugin):
    def __init__(self, monkeypatch, places="AMS:AMSTERDAM,OGG:MAUI,HNL:HONOLULU,LHR:LONDON"):
        monkeypatch.setenv("VBHUB_SERPAPI_KEY", "k")
        monkeypatch.setenv("VBHUB_FLIGHTS_TO", places)
        super().__init__(Settings(plugins=["flights"]), None, Store(":memory:"))
        self.calls = []
        self.day = TODAY

    def today(self):
        return self.day

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(params)
        code = params["arrival_id"]
        if params["engine"] == "google_flights":
            return SEARCH[code]
        return {"AMS": cal([("2026-12-10", 900), ("2026-12-18", 3300)]),        # Dec 10 is too soon
                "OGG": cal([("2026-12-19", 1900)]),
                "HNL": cal([("2026-12-20", 1800)]),
                "LHR": cal([("2027-02-05", 2500)])}[code]                     # too far out


def at_nine(monkeypatch):
    monkeypatch.setattr("vbhub.plugins.flights.dt.datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 12, 3, 9, tzinfo=tz))}))


def test_delta_one_check():
    assert delta_one(leg("MSP", "AMS", 500))
    assert delta_one(leg("MSP", "AMS", 500, plane="Airbus A350-900", ext=()))          # widebody, no amenity list
    assert not delta_one(leg("MSP", "LAX", 230, **FIRST))                             # domestic First
    assert not delta_one(leg("MSP", "CDG", 480, airline="Air France"))                # partner business
    assert not delta_one({**leg("MSP", "AMS", 500), "plane_and_crew_by": "Operated by KLM"})
    hop = [leg("MSP", "JFK", 170, **FIRST), leg("JFK", "AMS", 430)]
    assert qualifies(hop, "long") and not qualifies(hop, "all")
    assert not qualifies([leg("MSP", "ORD", 90, **FIRST)], "long")                    # nothing long enough


def test_flight_helpers():
    assert parse_places("LHR:London, cdg") == [("LHR", "LONDON"), ("CDG", "CDG")]
    best = cheapest(cal([("2026-12-17", 4000), ("2026-12-18", 3450), ("2027-01-02", 100)])["prices"],
                    dt.date(2026, 12, 17), dt.date(2026, 12, 31))
    assert best == {"outbound": "2026-12-18", "return": "2026-12-25", "price": 3450}
    assert itinerary(SEARCH["AMS"]) == {"route": ["MSP", "JFK", "AMS"], "stops": 1, "price": 3300, "level": "low"}
    assert itinerary(SEARCH["AMS"], "all")["price"] == 3600                            # nonstop only
    assert itinerary(SEARCH["HNL"]) is None and itinerary({}) is None


def test_check_keeps_only_delta_one(monkeypatch):
    p = FakeFlights(monkeypatch)
    assert asyncio.run(p.build()) is None                          # nothing until the first check
    at_nine(monkeypatch)
    assert asyncio.run(p.watch()) is None
    first = [c for c in p.calls if c["engine"] == "google_flights_calendar"][0]
    assert first["travel_class"] == 3 and first["include_airlines"] == "DL"
    assert first["date_range_start"] == "2026-12-17" and first["date_range_end"] == "2027-01-28"
    rows = p.kv("checked")["rows"]
    assert [(r["name"], r["price"]) for r in rows] == [("MAUI", 2890), ("AMSTERDAM", 3300)]   # Honolulu: First only
    shown = asyncio.run(p.build())
    assert len(shown) == 2                                         # one page, then the best deal
    listing, detail = to_ascii(shown[0]), grid_to_text(shown[1])
    assert "DELTA ONE" in listing and listing.index("MAUI") < listing.index("AMSTERDAM")
    assert "DEC 19" in listing and "$2890" in listing and "HONOLULU" not in listing
    assert "BEST DELTA ONE DEAL" in detail and "MSP-OGG" in detail
    assert "NONSTOP" not in detail and "MAUI" not in detail                 # the route says it all
    assert "DEC 19 - DEC 26" in detail and "$2,890 ROUND TRIP" in detail


def test_checks_spread_out_to_fit_the_plan(monkeypatch):
    nine = ",".join(f"X{i}:CITY{i}" for i in range(9))
    assert FakeFlights(monkeypatch, nine).every == 3               # 18 searches a check, 240 a month
    assert FakeFlights(monkeypatch, "AMS:A,OGG:M").every == 1
    p = FakeFlights(monkeypatch)
    at_nine(monkeypatch)
    asyncio.run(p.watch())
    n = len(p.calls)
    p.day = TODAY + dt.timedelta(days=p.every - 1)
    asyncio.run(p.watch())
    assert len(p.calls) == n                                       # not due yet
    p.day = TODAY + dt.timedelta(days=p.every)
    asyncio.run(p.watch())
    assert len(p.calls) > n


def test_price_alert_once(monkeypatch):
    monkeypatch.setenv("VBHUB_FLIGHTS_ALERT_UNDER", "3000")
    p = FakeFlights(monkeypatch)
    at_nine(monkeypatch)

    async def nothing(*a, **kw):
        return None
    p.alert = nothing
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and "MSP-OGG" in grid_to_text(m.grid)
    p.kv_set("checked", {})
    assert asyncio.run(p.watch()) is None                          # same deal, not again


def test_screens_fit_and_page():
    rows = [{"name": "AMSTERDAM", "outbound": "2026-12-18", "price": 12345.0}]
    assert "$12345" in to_ascii(list_grid("DELTA ONE", 7, rows))
    paged = to_ascii(list_grid("DELTA ONE", 7, rows, 2, 2))
    assert "DELTA ONE 2/2" in paged and "7 NTS" in paged
    r = {"code": "AMS", "name": "AMSTERDAM", "origin": "MSP", "outbound": "2026-12-18", "return": None, "price": 3000}
    assert "MSP-AMS" in grid_to_text(detail_grid("DELTA ONE", r))
    r["detail"] = {"route": ["MSP", "BOS", "LIS"], "stops": 1, "price": 3513, "level": "low"}
    assert grid_to_text(detail_grid("DELTA ONE", r)).split(" | ")[1] == "MSP-BOS-LIS"


def test_rotation_plays_every_page_then_the_deal_back_to_back(monkeypatch):
    from vbhub.rotation import Rotator

    class Sched:
        def __init__(self):
            self.sent, self.current = [], None

        def submit(self, m):
            self.sent.append(m)
            return m
    p = FakeFlights(monkeypatch, ",".join(f"X{i}:CITY{i}" for i in range(7)))
    p.kv_set("checked", {"day": "2026-12-03", "rows": [
        {"code": f"X{i}", "name": f"CITY{i}", "origin": "MSP", "outbound": "2026-12-20", "return": "2026-12-27",
         "price": 3000 + i} for i in range(7)]})
    s = Sched()
    r = Rotator(Settings(plugins=["flights"]), s, {"flights": p})
    r.config = {"blocks": [], "default": ["flights"]}
    for _ in range(4):
        asyncio.run(r.step())
    shown = [grid_to_text(m.grid) for m in s.sent]
    assert "DELTA ONE 1/2" in shown[0] and "DELTA ONE 2/2" in shown[1] and "BEST DELTA ONE DEAL" in shown[2]
    assert "DELTA ONE 1/2" in shown[3]                              # then the set starts over next turn
