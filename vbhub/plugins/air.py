"""Air quality at home: the US AQI from Open-Meteo (free, no key), and a heads-up when smoke rolls in.

  {yellow} AIR QUALITY     72
  MINNEAPOLIS
  MODERATE
  PM2.5 21 UG/M3
  TODAY'S HIGH 88

The screen joins the rotation once the air is Moderate or worse (AQI 51+), so a clean-air day
doesn't take a turn. When the AQI reaches the alert level it interrupts, once a day.
"""
from __future__ import annotations

from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin
from .weather import home_place

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
LEVELS = [(50, "GOOD", "green"), (100, "MODERATE", "yellow"), (150, "UNHEALTHY FOR SOME", "orange"),
          (200, "UNHEALTHY", "red"), (300, "VERY UNHEALTHY", "violet"), (10**6, "HAZARDOUS", "violet")]


def level(aqi: float) -> tuple[str, str]:
    for top, word, color in LEVELS:
        if aqi <= top:
            return word, color
    return LEVELS[-1][1:]


def air_grid(place: str, aqi: float, pm25: float | None, high: float | None):
    word, color = level(aqi)
    lines = [lr(f"{{{color}}} AIR QUALITY", str(round(aqi))), place[:22], word]
    if pm25 is not None:
        lines.append(f"PM2.5 {round(pm25)} UG/M3")
    if high is not None and round(high) > round(aqi):
        lines.append(f"TODAY'S HIGH {round(high)}")
    return render_lines(lines).grid


def today_high(data: dict, today: str) -> float | None:
    h = data.get("hourly") or {}
    vals = [v for t, v in zip(h.get("time") or [], h.get("us_aqi") or []) if str(t).startswith(today) and v is not None]
    return max(vals) if vals else None


class AirPlugin(Plugin):
    name = "air"
    title = "Air quality"
    about = "Air quality at home (Open-Meteo, no key)"
    options = [
        Opt("air_show_from", 51, "Joins the rotation from this AQI (51 = Moderate; 0 = every time round)", low=0),
        Opt("air_alert", 151, "Interrupts once a day at this AQI (151 = Unhealthy; 101 = unhealthy for "
            "sensitive groups; 0 = off)", low=0),
    ]
    default_interval = 1800

    async def reading(self):
        place = home_place(self.settings)
        if not place:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        data = await self.fetch_json(URL, {"latitude": place["lat"], "longitude": place["lon"],
                                           "current": "us_aqi,pm2_5", "hourly": "us_aqi",
                                           "timezone": "auto", "forecast_days": 1}, ttl=1200)
        cur = data.get("current") or {}
        if cur.get("us_aqi") is None:
            return None
        today = str(cur.get("time") or "")[:10] or self.today().isoformat()
        return place["name"], float(cur["us_aqi"]), cur.get("pm2_5"), today_high(data, today), today

    async def build(self):
        r = await self.reading()
        if not r or r[1] < self.get("air_show_from"):
            return None
        return air_grid(*r[:4])

    async def watch(self):
        at = self.get("air_alert")
        if at <= 0:
            return None
        r = await self.reading()
        if not r or r[1] < at or self.kv("alerted") == r[4]:
            return None
        self.kv_set("alerted", r[4])
        word = level(r[1])[0].title()
        await self.alert(f"Air quality: {word}", f"AQI {round(r[1])} at {r[0].title()}")
        return Message(grid=air_grid(*r[:4]), priority=PRIORITIES["high"], hold_seconds=600, ttl_seconds=3 * 3600,
                       key="air:alert")
