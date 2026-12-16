import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.business import BusinessPlugin, deals, grid, long_haul
from vbhub.render import grid_to_text, to_ascii
from vbhub.store import Store

HOME = (44.9778, -93.2650)


def dest(name, country, price, lat, lon, code="XX", start="2027-03-03"):
    return {"name": name, "country": country, "flight_price": price, "airline_code": code, "airline": "Air",
            "start_date": start, "end_date": "2027-03-10", "gps_coordinates": {"latitude": lat, "longitude": lon}}


EUROPE = [dest("Lisbon", "Portugal", 2140, 38.72, -9.14, "TP"), dest("Dublin", "Ireland", 2310, 53.35, -6.26, "EI",
                                                                       "2027-02-09"),
          dest("Lisbon", "Portugal", 2600, 38.72, -9.14, "DL")]
ASIA = [dest("Tokyo", "Japan", 3950, 35.68, 139.69, "NH", "2027-05-06")]
SOUTH = [dest("Bogotá", "Colombia", 2480, 4.71, -74.07, "AV", "2027-04-02")]
NEAR = [dest("Cancún", "Mexico", 900, 21.16, -86.85), dest("Bridgetown", "Barbados", 1200, 13.1, -59.6),
        dest("Toronto", "Canada", 700, 43.65, -79.38), dest("Somewhere", "Atlantis", 500, 40.0, -90.0)]


def test_only_long_haul_counts():
    assert long_haul(EUROPE[0], HOME) and long_haul(SOUTH[0], HOME)
    assert not any(long_haul(d, HOME) for d in NEAR)          # by country, and by distance (the last one)
    rows = deals(EUROPE + ASIA + SOUTH + NEAR, HOME)
    assert [(r["name"], r["price"], r["airline"]) for r in rows] == [
        ("LISBON", 2140, "TP"), ("DUBLIN", 2310, "EI"), ("BOGOTA", 2480, "AV"), ("TOKYO", 3950, "NH")]


def test_screen_fits():
    rows = deals(EUROPE + ASIA + SOUTH, HOME)
    text = to_ascii(grid(rows, "MSP", "7 NIGHTS"))
    assert "BUSINESS FROM MSP" in text and "TP MAR 3 $2140" in text and "ANY AIRLINE" in text
    for stay in ("WEEKEND", "7 NIGHTS", "14 NIGHTS"):                # the bottom row always fits whole
        assert grid_to_text(grid(rows, "MSP", stay)).split(" | ")[-1].endswith(stay)
    long = [{**rows[0], "name": "SAN CARLOS DE BARILOCHE", "price": 12345}]
    g = grid_to_text(grid(long, "MSP", "7 NIGHTS"))
    assert "$12345" in g                                        # the name gives way, the price never does


class Fake(BusinessPlugin):
    def __init__(self, monkeypatch, regions="europe,asia,south america"):
        monkeypatch.setenv("VBHUB_SERPAPI_KEY", "k")
        monkeypatch.setenv("VBHUB_BUSINESS_REGIONS", regions)
        monkeypatch.setenv("VBHUB_WEATHER_LAT", str(HOME[0]))
        monkeypatch.setenv("VBHUB_WEATHER_LON", str(HOME[1]))
        super().__init__(Settings(plugins=["business"]), None, Store(":memory:"))
        self.calls = []

    def today(self):
        return dt.date(2026, 12, 16)

    def now(self):
        return dt.datetime(2026, 12, 16, 9)

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(params)
        by = {"/m/02j9z": EUROPE + NEAR, "/m/0j0k": ASIA, "/m/06n3y": SOUTH}
        return {"destinations": by[params["arrival_area_id"]]}


def test_one_search_per_region_and_spaced_to_its_share(monkeypatch):
    p = Fake(monkeypatch)
    assert asyncio.run(p.build()) is None                       # nothing until the first check
    asyncio.run(p.watch())
    assert len(p.calls) == 3 and all(c["travel_class"] == 3 and c["departure_id"] == "MSP" for c in p.calls)
    assert p.every == 3                                         # 3 searches a check, 30 a month
    asyncio.run(p.watch())
    assert len(p.calls) == 3                                    # not due again yet
    shown = to_ascii(asyncio.run(p.build()))
    assert "LISBON" in shown and "CANC" not in shown


def test_a_bad_region_is_named(monkeypatch):
    import pytest

    from vbhub.options import SettingError
    with pytest.raises(SettingError, match="atlantis"):
        Fake(monkeypatch, regions="europe,atlantis")


def test_delta_one_deals_leave_room_for_it(monkeypatch):
    from vbhub.plugins.flights import FlightsPlugin
    monkeypatch.setenv("VBHUB_SERPAPI_KEY", "k")
    alone = FlightsPlugin(Settings(plugins=["flights"]), None).every
    shared = FlightsPlugin(Settings(plugins=["flights", "business"]), None).every
    assert (alone, shared) == (7, 8)                            # 240 a month alone; 210 with this screen's 30
