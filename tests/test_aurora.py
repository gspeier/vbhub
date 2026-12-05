"""Northern lights: Kp forecast and the aurora screen."""
import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from vbhub.config import Settings
from vbhub.plugins.aurora import AuroraPlugin, chance, kp_needed, parse_kp, tonight_max
from vbhub.render import grid_to_text
from vbhub.store import Store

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


# ------------------------------------------------------------------- aurora -----
KP_ROWS = [["time_tag", "kp", "observed", "noaa_scale"],
           ["2026-12-04 00:00:00", "3.33", "observed", None],
           ["2026-12-04 03:00:00", "5.67", "estimated", "G2"],
           ["2026-12-04 06:00:00", "6.00", "predicted", "G2"]]


def test_kp_parsing_and_thresholds():
    rows = parse_kp(KP_ROWS)
    assert rows == parse_kp([{"time_tag": r[0], "kp": r[1], "observed": r[2]} for r in KP_ROWS[1:]])
    assert kp_needed(44.98) == 6 and kp_needed(46.79) == 5
    evening = dt.datetime(2026, 12, 3, 20, 0, tzinfo=TZ)
    assert tonight_max(rows, evening) == 6.0
    assert chance(6.0, 5) == "LIKELY" and chance(5.67, 6) == "POSSIBLE" and chance(2, 6) == ""


def test_aurora_screen_only_on_good_nights():
    clouds = {"hourly": {"time": [f"2026-12-03T{h:02d}:00" for h in range(24)] + [f"2026-12-04T{h:02d}:00" for h in range(24)],
                         "cloud_cover": [10] * 48}}
    a = fake(AuroraPlugin(Settings(), None, Store(":memory:")),
             lambda url, p: KP_ROWS if "swpc" in url else clouds)
    a.now = lambda: dt.datetime(2026, 12, 3, 20, 0, tzinfo=TZ)
    text = grid_to_text(asyncio.run(a.build()))
    assert "AURORA TONIGHT" in text and "DULUTH" in text and "LIKELY" in text and "CLEAR SKIES" in text
    quiet = fake(AuroraPlugin(Settings(), None), lambda url, p: [KP_ROWS[0], ["2026-12-04 03:00:00", "2.0", "predicted"]]
                 if "swpc" in url else clouds)
    quiet.now = a.now
    assert asyncio.run(quiet.build()) is None
