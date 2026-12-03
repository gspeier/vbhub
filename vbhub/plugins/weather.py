"""Current conditions + today's high/low from Open-Meteo (free, no API key).

Places, in turn: home (VBHUB_WEATHER_LAT/LON/LABEL) every other screen, then each of
VBHUB_WEATHER_PLACES (e.g. the cabin) and anywhere the family calendar says we're traveling:
the current stop of a trip under way, or the first stop of one starting within
VBHUB_WEATHER_TRIP_DAYS days (default 7).

  VBHUB_WEATHER_PLACES=Duluth|46.7867|-92.1005          name|latitude|longitude, ';' between places
"""
from __future__ import annotations

import datetime as dt
import logging

from .base import Plugin

log = logging.getLogger("vbhub.weather")

URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> short labels that fit on the board
CONDITIONS = {
    0: "CLEAR", 1: "MOSTLY CLEAR", 2: "PT CLOUDY", 3: "OVERCAST", 45: "FOG", 48: "FREEZING FOG",
    51: "LT DRIZZLE", 53: "DRIZZLE", 55: "HVY DRIZZLE", 56: "FRZ DRIZZLE", 57: "FRZ DRIZZLE",
    61: "LT RAIN", 63: "RAIN", 65: "HEAVY RAIN", 66: "FRZ RAIN", 67: "FRZ RAIN",
    71: "LT SNOW", 73: "SNOW", 75: "HEAVY SNOW", 77: "SNOW GRAINS",
    80: "SHOWERS", 81: "SHOWERS", 82: "HVY SHOWERS", 85: "SNOW SHOWERS", 86: "SNOW SHOWERS",
    95: "T-STORMS", 96: "T-STORM HAIL", 99: "T-STORM HAIL",
}


def temp_color(temp: float, units: str) -> str:
    f = temp if units == "fahrenheit" else temp * 9 / 5 + 32
    if f < 32:
        return "blue"
    if f < 60:
        return "green"
    if f < 80:
        return "yellow"
    if f < 90:
        return "orange"
    return "red"


def format_weather(data: dict, label: str, units: str = "fahrenheit", color_bar: bool = True) -> list[str]:
    cur, day = data["current"], data["daily"]
    t = round(cur["temperature_2m"])
    cond = CONDITIONS.get(int(cur.get("weather_code", -1)), "")
    hi, lo = round(day["temperature_2m_max"][0]), round(day["temperature_2m_min"][0])
    wind = round(cur.get("wind_speed_10m", 0))
    wind_unit = "MPH" if units == "fahrenheit" else "KMH"
    precip = day.get("precipitation_probability_max", [None])[0]

    lines = [label.upper(), f"NOW {t}° {cond}".strip(), f"HI {hi}°  LO {lo}°", f"WIND {wind} {wind_unit}"]
    if precip is not None:
        lines.append(f"PRECIP {round(precip)}%")
    if color_bar:
        lines.append(("{" + temp_color(cur["temperature_2m"], units) + "}") * 22)
    return lines


def home_place(settings) -> dict | None:
    lat, lon = settings.opt("weather_lat"), settings.opt("weather_lon")
    if not lat or not lon:
        return None
    return {"name": str(settings.opt("weather_label", "HOME")).upper(), "lat": float(lat), "lon": float(lon),
            "home": True}


def extra_places(settings) -> list[dict]:
    """VBHUB_WEATHER_PLACES: 'Duluth|46.7867|-92.1005; Duluth|46.78|-92.10'. Bad entries are skipped."""
    out = []
    for item in str(settings.opt("weather_places", "") or "").split(";"):
        parts = [p.strip() for p in item.split("|")]
        if len(parts) != 3 or not parts[0]:
            continue
        try:
            out.append({"name": parts[0].upper(), "lat": float(parts[1]), "lon": float(parts[2])})
        except ValueError:
            log.warning("VBHUB_WEATHER_PLACES: can't read %r (want name|lat|lon)", item)
    return out


async def trip_places(trip, today: dt.date, ahead: int = 7) -> list[dict]:
    """Where the family is or is about to be: the current stop of each trip under way, and the
    first stop of each trip starting within `ahead` days. [{"name", "lat", "lon"}]"""
    from .trip import _d, current_leg, trip_span       # here, since trip.py imports this module
    out = []
    for t in await trip._trips():
        start, end = trip_span(t)
        legs = t.get("legs", [])
        if not legs or today > end or (start - today).days > ahead:
            continue
        cur = current_leg(t, today) if start <= today else None
        leg = cur[1] if cur else next((g for g in legs if _d(g["arrive"]) >= today), legs[0])
        try:
            place = await trip._place(leg)
        except Exception as e:  # noqa: BLE001  one city we can't find shouldn't hide the rest
            log.info("weather: can't place %s (%s)", leg.get("city"), e)
            continue
        out.append({"name": leg["city"].upper(), "lat": place["lat"], "lon": place["lon"]})
    return out


async def all_places(settings, peers: dict, trips: bool = True) -> list[dict]:
    """Home, then the extra places, then travel destinations from the family calendar."""
    places = [p for p in [home_place(settings)] if p] + extra_places(settings)
    if trips and "trip" in peers:
        try:
            today = dt.datetime.now(settings.zone).date()
            ahead = int(settings.opt("weather_trip_days", 7))
            for t in await trip_places(peers["trip"], today, ahead):
                if not any(abs(t["lat"] - p["lat"]) < 0.2 and abs(t["lon"] - p["lon"]) < 0.2 for p in places):
                    places.append({**t, "trip": True})
        except Exception as e:  # noqa: BLE001  the calendar being down shouldn't stop the weather
            log.info("weather: no trip places (%s)", e)
    return places


class WeatherPlugin(Plugin):
    name = "weather"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.peers: dict = {}          # set by the app: the trip plugin, for travel destinations
        self._i = 0

    async def _data(self, place: dict | None = None) -> tuple[dict, str]:
        place = place or home_place(self.settings)
        if not place:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        units = str(self.settings.opt("weather_units", "fahrenheit")).lower()
        params = {
            "latitude": place["lat"], "longitude": place["lon"],
            "current": "temperature_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": units,
            "wind_speed_unit": "mph" if units == "fahrenheit" else "kmh",
            "timezone": "auto", "forecast_days": 1,
        }
        return await self.fetch_json(URL, params, ttl=600), units

    async def summary(self) -> dict:
        """Numbers for other screens (the morning summary)."""
        data, units = await self._data()
        cur, day = data["current"], data["daily"]
        return {"temp": round(cur["temperature_2m"]), "cond": CONDITIONS.get(int(cur.get("weather_code", -1)), ""),
                "hi": round(day["temperature_2m_max"][0]), "lo": round(day["temperature_2m_min"][0]),
                "precip": day.get("precipitation_probability_max", [None])[0]}

    async def places(self) -> list[dict]:
        return await all_places(self.settings, self.peers)

    async def build(self):
        """Home every other turn; the other places take turns in between."""
        places = await self.places()
        if not places:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        home, others = places[0], places[1:]
        k = self._i
        self._i += 1
        place = home if not others or k % 2 == 0 else others[(k // 2) % len(others)]
        data, units = await self._data(place)
        label = ("{blue} " if place.get("trip") else "") + place["name"]
        return format_weather(data, label, units, self.settings.opt_bool("weather_color_bar", True))
