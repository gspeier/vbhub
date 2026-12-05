import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from vbhub.config import Settings
from vbhub.plugins.base import to_grid
from vbhub.plugins.weather import WeatherPlugin, extra_places, format_weather
from vbhub.render import grid_to_text

SAMPLE = {
    "current": {"temperature_2m": 18.4, "weather_code": 73, "wind_speed_10m": 11.2},
    "daily": {"temperature_2m_max": [24.1], "temperature_2m_min": [9.6],
              "precipitation_probability_max": [70]},
}


def test_format_weather_fits_board():
    lines = format_weather(SAMPLE, "Minneapolis")
    assert lines[:5] == ["MINNEAPOLIS", "NOW 18° SNOW", "HI 24°  LO 10°", "WIND 11 MPH", "PRECIP 70%"]
    grid, warnings = to_grid(lines)
    assert not warnings
    assert grid[5] == [67] * 22  # blue bar: below freezing


def test_five_day_forecast_layout():
    import datetime as dt

    from vbhub.plugins.forecast import day_row, forecast_lines
    from vbhub.render import cell_len, grid_to_text
    data = {"daily": {"time": ["2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07"],
                      "temperature_2m_max": [34.2, 28, 31, 22, 65],
                      "temperature_2m_min": [21, 12, 18, -24.6, 40],
                      "weather_code": [73, 0, 2, 75, 66],
                      "precipitation_probability_max": [60, 0, 10, 90, 80]}}
    lines = forecast_lines(data, "MINNEAPOLIS")
    assert lines[0] == "MINNEAPOLIS 5-DAY" and len(lines) == 6
    grid, warnings = to_grid(lines)
    assert not warnings
    t = grid_to_text(grid)
    assert "THU 34/21   SNOW 60%" in t and "FRI 28/12   CLEAR" in t
    assert "SUN 22/-25  HVY SNOW" in t                     # % dropped: no room
    assert "MON 65/40   FRZ RAIN" in t
    assert grid[1][0] == 66 and grid[4][0] == 67 and grid[5][0] == 65   # green 34, blue 22, yellow 65
    assert cell_len(day_row(dt.date(2027, 1, 4), -12, -25, 85, 70, "fahrenheit")) <= 22
    assert forecast_lines(data, "{blue} TURIN")[0] == "{blue} TURIN 5-DAY"


TZ = ZoneInfo("America/Chicago")


OPEN_METEO = {"current": {"temperature_2m": 18.2, "weather_code": 71, "wind_speed_10m": 9},
              "daily": {"temperature_2m_max": [24], "temperature_2m_min": [9], "precipitation_probability_max": [40]}}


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


# ------------------------------------------------------------------- weather ----
def test_weather_takes_turns_between_home_ely_and_the_trip():
    seen = []
    w = fake(WeatherPlugin(Settings(), None), lambda url, p: (seen.append(p["latitude"]), OPEN_METEO)[1])
    w.peers = {"trip": Trip()}
    labels = [grid_to_text(to_grid(asyncio.run(w.build()))[0]).split(" | ")[0] for _ in range(4)]
    assert labels == ["MINNEAPOLIS", "DULUTH", "MINNEAPOLIS", "■ MILAN"]          # trips get a blue tile
    assert seen == [44.9778, 46.7867, 44.9778, 45.46]
    assert [p["name"] for p in extra_places(Settings())] == ["DULUTH"]              # the bad entry is skipped
