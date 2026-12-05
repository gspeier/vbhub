"""National Weather Service alerts."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from vbhub.config import Settings
from vbhub.plugins.nws import NWSPlugin, in_us
from vbhub.render import grid_to_text
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


@pytest.fixture(autouse=True)
def places(monkeypatch):
    monkeypatch.setenv("VBHUB_WEATHER_LAT", "44.9778")
    monkeypatch.setenv("VBHUB_WEATHER_LON", "-93.2650")
    monkeypatch.setenv("VBHUB_WEATHER_LABEL", "Minneapolis")
    monkeypatch.setenv("VBHUB_WEATHER_PLACES", "Duluth|46.7867|-92.1005; bad entry")


class Trip:
    """Stands in for the trip plugin: one trip, under way, now in Milan."""
    async def _trips(self):
        today = dt.datetime.now(TZ).date()
        d = lambda n: (today + dt.timedelta(days=n)).isoformat()
        return [{"name": "Europe", "start": d(-3), "end": d(5),
                 "legs": [{"city": "Paris", "arrive": d(-3), "depart": d(-1)},
                          {"city": "Milan", "arrive": d(-1), "depart": d(5)}]}]

    async def _place(self, leg):
        return {"Paris": {"lat": 48.86, "lon": 2.35}, "Milan": {"lat": 45.46, "lon": 9.19}}[leg["city"]]


def fake(plugin, handler):
    async def fetch_json(url, params=None, ttl=0, headers=None):
        return handler(url, params or {})
    plugin.fetch_json = fetch_json
    return plugin


def test_nws_alerts_for_us_places_only_and_home_warnings_interrupt():
    feature = lambda event, i: {"properties": {"id": f"urn:{i}", "event": event, "status": "Actual",
                                                "ends": "2026-12-04T18:00:00-06:00"}}
    calls = []

    def nws(url, p):
        calls.append(p["point"])
        if p["point"].startswith("44.97"):
            return {"features": [feature("Winter Storm Warning", 1), feature("Wind Chill Advisory", 2)]}
        return {"features": [feature("Winter Weather Advisory", 3)]}
    n = fake(NWSPlugin(Settings(), None, Store(":memory:")), nws)
    n.peers = {"trip": Trip()}
    screen = grid_to_text(asyncio.run(n.build()))
    assert "WINTER STORM WARNING" in screen and "MINNEAPOLIS" in screen and "+1 MORE" in screen
    assert {a["place"] for a in asyncio.run(n.active())} == {"MINNEAPOLIS", "DULUTH"}
    assert not any(c.startswith("45.46") for c in calls) and not in_us({"lat": 45.46, "lon": 9.19})   # none for Milan
    msg = asyncio.run(n.watch())
    assert "WINTER STORM" in grid_to_text(msg.grid) and msg.priority == 90 and not msg.bypass_quiet
    assert asyncio.run(n.watch()) is None                                          # once per alert
