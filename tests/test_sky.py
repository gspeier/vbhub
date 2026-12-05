"""Sun and moon."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from vbhub.config import Settings
from vbhub.plugins.sky import SkyPlugin, full_moon_tonight, moon, moon_name, phase_times
from vbhub.render import grid_to_text, to_ascii

TZ = ZoneInfo("America/Chicago")


@pytest.fixture(autouse=True)
def places(monkeypatch):
    monkeypatch.setenv("VBHUB_WEATHER_LAT", "44.9778")
    monkeypatch.setenv("VBHUB_WEATHER_LON", "-93.2650")
    monkeypatch.setenv("VBHUB_WEATHER_LABEL", "Minneapolis")
    monkeypatch.setenv("VBHUB_WEATHER_PLACES", "Duluth|46.7867|-92.1005; bad entry")


def fake(plugin, handler):
    async def fetch_json(url, params=None, ttl=0, headers=None):
        return handler(url, params or {})
    plugin.fetch_json = fetch_json
    return plugin


# ---------------------------------------------------------------------- sky -----
def test_moon_phases_match_published_times():
    fulls = phase_times(dt.datetime(2024, 12, 20, tzinfo=dt.timezone.utc), full=True)
    known = dt.datetime(2024, 12, 15, 9, 2, tzinfo=dt.timezone.utc)
    assert min(abs((f - known).total_seconds()) for f in fulls) < 300
    assert moon(dt.datetime(2024, 12, 15, 9, 0, tzinfo=dt.timezone.utc))["phase"] == "FULL MOON"
    full = full_moon_tonight(dt.datetime(2024, 12, 14, 12, 30, tzinfo=TZ))
    assert full and moon_name(full, TZ) == "COLD"
    assert full_moon_tonight(dt.datetime(2024, 12, 10, 12, 30, tzinfo=TZ)) is None


def test_sky_screen_and_morning_line():
    sun = {"daily": {"time": ["2026-12-02", "2026-12-03", "2026-12-04"],
                     "sunrise": ["2026-12-02T07:37", "2026-12-03T07:38", "2026-12-04T07:39"],
                     "sunset": ["2026-12-02T16:32", "2026-12-03T16:32", "2026-12-04T16:32"],
                     "daylight_duration": [31814, 31740, 31670]}}
    s = fake(SkyPlugin(Settings(), None), lambda url, p: sun)
    s.now = lambda: dt.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
    text = to_ascii(asyncio.run(s.build()))
    assert "SUNRISE          7:38A" in text and "-1M 14S" in text and "MOON" in text
    lines = asyncio.run(s.morning_lines(dt.date(2026, 12, 3)))
    assert any("7:38A" in x and "4:32P" in x for x in lines)
    s.now = lambda: dt.datetime(2026, 12, 23, 9, 0, tzinfo=TZ)                  # full moon that evening
    assert "FULL MOON" in grid_to_text(asyncio.run(s.build()))
