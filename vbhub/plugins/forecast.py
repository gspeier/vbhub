"""5-day forecast from Open-Meteo (free, no API key), one place per screen.

  MINNEAPOLIS 5-DAY
  ■ THU 34/21   SNOW 60%
  ■ FRI 28/12   CLEAR
  ■ SAT 31/18   PT CLDY
  ■ SUN 22/-4   CLEAR
  ■ MON 30/20   LT SNOW

Each row: a tile colored by the day's high (blue below freezing, green, yellow, orange, red), the
day, high/low, and the sky. Rain or snow chances of 30% and up are added when they fit.

Places take turns: home (VBHUB_WEATHER_LAT/LON/LABEL), each of VBHUB_WEATHER_PLACES (Duluth), and
any trip destination from the family calendar, the same places as the weather screen.
"""
from __future__ import annotations

import datetime as dt

from ..render import cell_len
from .base import Plugin
from .weather import URL, all_places, temp_color

DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
COND_W = 8                                     # room left for the sky after "■ THU 34/21   "
# WMO weather codes -> at most 8 letters
SHORT = {
    0: "CLEAR", 1: "CLEAR", 2: "PT CLDY", 3: "CLOUDY", 45: "FOG", 48: "FOG",
    51: "DRIZZLE", 53: "DRIZZLE", 55: "DRIZZLE", 56: "FRZ DRZL", 57: "FRZ DRZL",
    61: "LT RAIN", 63: "RAIN", 65: "HVY RAIN", 66: "FRZ RAIN", 67: "FRZ RAIN",
    71: "LT SNOW", 73: "SNOW", 75: "HVY SNOW", 77: "SNOW",
    80: "SHOWERS", 81: "SHOWERS", 82: "SHOWERS", 85: "SNOW", 86: "HVY SNOW",
    95: "T-STORMS", 96: "T-STORMS", 99: "T-STORMS",
}
WET = {c for c in SHORT if c >= 51}


def day_row(day: dt.date, hi: float, lo: float, code: int | None, precip: float | None, units: str) -> str:
    sky = SHORT.get(int(code), "") if code is not None else ""
    if code is not None and int(code) in WET and precip is not None and precip >= 30:
        with_pct = f"{sky} {round(precip)}%"
        sky = with_pct if len(with_pct) <= COND_W else sky
    temps = f"{round(hi)}/{round(lo)}"
    return "{" + temp_color(hi, units) + "} " + f"{DAYS[day.weekday()]} {temps:<7} {sky}".rstrip()


def forecast_lines(data: dict, label: str, units: str = "fahrenheit", days: int = 5) -> list:
    d = data["daily"]
    n = min(days, len(d.get("time", [])))
    precip = d.get("precipitation_probability_max") or [None] * n
    codes = d.get("weather_code") or [None] * n
    head = f"{label} 5-DAY"
    lines = [head if cell_len(head) <= 22 else label]
    for i in range(n):
        lines.append((day_row(dt.date.fromisoformat(d["time"][i]), d["temperature_2m_max"][i],
                              d["temperature_2m_min"][i], codes[i], precip[i], units), "left"))
    return lines


class ForecastPlugin(Plugin):
    name = "forecast"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.peers: dict = {}          # set by the app: the trip plugin, for travel destinations
        self._i = 0

    async def build(self):
        places = await all_places(self.settings, self.peers)
        if not places:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        place = places[self._i % len(places)]
        self._i += 1
        units = str(self.settings.opt("weather_units", "fahrenheit")).lower()
        params = {
            "latitude": place["lat"], "longitude": place["lon"],
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": units, "timezone": "auto", "forecast_days": 5,
        }
        data = await self.fetch_json(URL, params, ttl=1800)
        label = ("{blue} " if place.get("trip") else "") + place["name"]
        return forecast_lines(data, label, units)
