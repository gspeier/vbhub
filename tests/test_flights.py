import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.flights import FlightsPlugin, cheapest, detail_grid, itinerary, list_grid, parse_places
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

TODAY = dt.date(2026, 12, 3)


def cal(prices):
    return {"prices": [{"outbound_date": d, "return_date": (dt.date.fromisoformat(d) + dt.timedelta(days=7)).isoformat(),
                        "price": p} for d, p in prices]}


def search():
    leg = lambda a, b: {"departure_airport": {"id": a}, "arrival_airport": {"id": b}}  # noqa: E731
    return {"best_flights": [{"price": 3600, "flights": [leg("MSP", "AMS")]}],
            "other_flights": [{"price": 3450, "flights": [leg("MSP", "AMS")]},
                              {"price": 3300, "flights": [leg("MSP", "JFK"), leg("JFK", "AMS")]}],
            "price_insights": {"price_level": "low"}}


class FakeFlights(FlightsPlugin):
    def __init__(self, monkeypatch):
        monkeypatch.setenv("VBHUB_SERPAPI_KEY", "k")
        monkeypatch.setenv("VBHUB_FLIGHTS_TO", "LHR:LONDON,AMS:AMSTERDAM,DUB:DUBLIN")
        super().__init__(Settings(plugins=["flights"]), None, Store(":memory:"))
        self.calls = []

    def _today(self):
        return TODAY

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(params)
        if params["engine"] == "google_flights":
            return search()
        return {"LHR": cal([("2026-12-10", 2000), ("2026-12-22", 4210)]),     # Dec 10 is too soon
                "AMS": cal([("2026-12-18", 3450), ("2026-12-30", 3900)]),
                "DUB": cal([("2027-01-05", 2500)])}[params["arrival_id"]]       # too far out


def test_helpers():
    assert parse_places("LHR:London, cdg") == [("LHR", "LONDON"), ("CDG", "CDG")]
    best = cheapest(cal([("2026-12-17", 4000), ("2026-12-18", 3450), ("2027-01-02", 100)])["prices"],
                    dt.date(2026, 12, 17), dt.date(2026, 12, 31))
    assert best == {"outbound": "2026-12-18", "return": "2026-12-25", "price": 3450}
    it = itinerary(search())
    assert it == {"route": ["MSP", "JFK", "AMS"], "stops": 1, "price": 3300, "level": "low"}
    assert itinerary({}) is None


def test_daily_check_and_screens(monkeypatch):
    p = FakeFlights(monkeypatch)
    assert asyncio.run(p.build()) is None                          # nothing until the first check
    monkeypatch.setattr("vbhub.plugins.flights.dt.datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 12, 3, 9, tzinfo=tz))}))
    assert asyncio.run(p.watch()) is None
    cal_calls = [c for c in p.calls if c["engine"] == "google_flights_calendar"]
    assert len(cal_calls) == 3 and cal_calls[0]["travel_class"] == 3 and cal_calls[0]["include_airlines"] == "DL"
    assert cal_calls[0]["date_range_start"] == "2026-12-17" and cal_calls[0]["date_range_end"] == "2026-12-31"
    assert len(p.calls) == 4                                       # plus one detail search for the best deal
    asyncio.run(p.watch())
    assert len(p.calls) == 4                                       # once a day
    listing = to_ascii(asyncio.run(p.build()))
    assert "DELTA ONE" in listing and "7 NIGHTS" in listing
    assert listing.index("AMSTERDAM") < listing.index("LONDON") and "DUBLIN" not in listing
    assert "DEC 18" in listing and "$3450" in listing
    detail = grid_to_text(asyncio.run(p.build()))
    assert "BEST DELTA ONE DEAL" in detail and "MSP-JFK-AMS 1 STOP" in " ".join(detail.split())
    assert "DEC 18 - DEC 25" in detail and "$3,300 ROUND TRIP" in detail and "LOW FOR THIS ROUTE" in detail


def test_price_alert_once(monkeypatch):
    monkeypatch.setenv("VBHUB_FLIGHTS_ALERT_UNDER", "3500")
    p = FakeFlights(monkeypatch)
    monkeypatch.setattr("vbhub.plugins.flights.dt.datetime", type("D", (dt.datetime,), {
        "now": classmethod(lambda cls, tz=None: dt.datetime(2026, 12, 3, 9, tzinfo=tz))}))

    async def nothing(*a, **kw):
        return None
    p.alert = nothing
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and "AMSTERDAM" in grid_to_text(m.grid)
    p.kv_set("checked", {})
    assert asyncio.run(p.watch()) is None                          # same deal, not again


def test_rows_fit_with_big_prices():
    rows = [{"name": "AMSTERDAM", "outbound": "2026-12-18", "price": 12345.0}]
    out = to_ascii(list_grid("DELTA ONE", 7, rows))
    assert "AMSTERD" in out and "$12345" in out
    r = {"code": "AMS", "name": "AMSTERDAM", "origin": "MSP", "outbound": "2026-12-18", "return": None, "price": 3000}
    assert "MSP-AMS" in grid_to_text(detail_grid("DELTA ONE", r))
