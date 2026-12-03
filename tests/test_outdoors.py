import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.air import AirPlugin, air_grid, level
from vbhub.plugins.gas import gas_grid, latest_two, parse_areas
from vbhub.plugins.lake import lake_grid, parse_csv, summary
from vbhub.plugins.quakes import ago, quake_grid, quakes, short_place
from vbhub.plugins.snowfall import parse_cli, snow_grid
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

UTC = dt.timezone.utc


def test_air_levels_and_screen():
    assert level(42) == ("GOOD", "green") and level(160)[0] == "UNHEALTHY"
    out = grid_to_text(air_grid("MINNEAPOLIS", 72, 21.4, 88))
    assert "AIR QUALITY" in out and "72" in out and "MODERATE" in out and "PM2.5 21" in out and "HIGH 88" in out


def test_air_skips_clean_days_and_alerts_once(monkeypatch):
    monkeypatch.setenv("VBHUB_WEATHER_LAT", "44.98")
    monkeypatch.setenv("VBHUB_WEATHER_LON", "-93.27")
    p = AirPlugin(Settings(plugins=["air"]), None, Store(":memory:"))
    aqi = {"v": 30}

    async def fake(url, params=None, ttl=0, headers=None):
        return {"current": {"time": "2026-07-01T15:00", "us_aqi": aqi["v"], "pm2_5": 5},
                "hourly": {"time": ["2026-07-01T16:00"], "us_aqi": [aqi["v"] + 10]}}
    p.fetch_json = fake
    assert asyncio.run(p.build()) is None and asyncio.run(p.watch()) is None
    aqi["v"] = 170
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and "UNHEALTHY" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None


CSV = ",2024,2025,2026\n" + "\n".join(
    f"{d},{40 + d / 100:.2f},{38 + d / 100:.2f}," + (f"{39.5 + d / 100:.2f}" if d <= 337 else "") for d in range(1, 367))


def test_lake_summary():
    s = summary(parse_csv(CSV), dt.date(2026, 12, 3))           # day 337
    assert round(s["temp"], 1) == 42.9 and s["week"] > 0 and s["since"] == ("WARMEST", 2024)
    out = grid_to_text(lake_grid("superior", s))
    assert "LAKE SUPERIOR" in out and "SURFACE 43" in out and "NORMAL TODAY 42" in out


def test_lake_record():
    data = {2024: {10: 35.0}, 2025: {10: 36.0}, 2026: {10: 40.0}}
    s = summary(data, dt.date(2026, 1, 12))
    assert s["since"] == ("WARMEST", None)
    assert "RECORD WARM FOR JAN 10" in grid_to_text(lake_grid("superior", s))
    data[2026][10] = 35.2
    assert summary(data, dt.date(2026, 1, 12))["since"] == ("COLDEST", 2024)


CLI = """
SNOWFALL (IN)
  YESTERDAY        0.3          0.1   0.2      0.0
  MONTH TO DATE    T            0.4  -0.4      1.1
  SINCE JUN 1      18.2        22.1  -3.9     12.1
  SINCE JUL 1      18.2        22.1  -3.9     12.1
  SNOW DEPTH       3

DEGREE DAYS
"""


def test_snowfall_report():
    s = parse_cli(CLI)
    assert s == {"total": 18.2, "normal": 22.1, "last_year": 12.1, "depth": 3.0}
    out = to_ascii(snow_grid("MSP", s))
    assert "SNOW SEASON" in out and "18.2 IN" in out and "3.9 IN BELOW NORMAL" in out and "ON THE GROUND" in out
    assert parse_cli("no snow section") is None


def test_quakes():
    assert short_place("45 km SSW of Hachinohe, Japan") == "HACHINOHE"
    assert short_place("Fiji region") == "FIJI"
    now = dt.datetime(2026, 12, 3, 12, tzinfo=UTC)
    t = int((now - dt.timedelta(days=2, hours=1)).timestamp() * 1000)
    assert ago(t, now) == "2D"
    data = {"features": [{"id": "a", "properties": {"mag": 7.1, "place": "120 km E of Tonga", "time": t, "tsunami": 1}},
                         {"id": "b", "properties": {"mag": None}}]}
    items = quakes(data)
    assert len(items) == 1 and items[0]["tsunami"]
    out = grid_to_text(quake_grid(items, now))
    assert "EARTHQUAKES" in out and "M7.1 TONGA" in out and "2D" in out


def test_gas():
    assert parse_areas("SMN:Minnesota, NUS") == [("SMN", "MINNESOTA"), ("NUS", "NUS")]
    data = {"response": {"data": [{"period": "2026-11-23", "value": "3.291"},
                                  {"period": "2026-11-30", "value": 3.252}]}}
    period, now, prev = latest_two(data)
    assert period == "2026-11-30" and now == 3.252 and prev == 3.291
    out = to_ascii(gas_grid([("MINNESOTA", now, prev), ("US AVERAGE", 3.51, 3.51)], period))
    assert "NOV 30" in out and "$3.25 -4C" in out and "$3.51 SAME" in out
