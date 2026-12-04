"""What's flying over the house right now: the nearest plane, where it's going, and how high.

  {blue} OVERHEAD NOW
  DELTA 1234
  ATLANTA
  TO MINNEAPOLIS
  3,200 FT  DESCENDING

Positions from the OpenSky Network (free; no account needed for this), routes from adsbdb.com
(free). The screen is skipped when nothing is up. Without an account OpenSky allows 400 small
lookups a day, so the hub only asks when this screen comes round (once a minute at most).
"""
from __future__ import annotations

import math
import time

from ..options import Opt
from ..render import render_lines
from .base import Plugin
from .weather import home_place

STATES = "https://opensky-network.org/api/states/all"
ROUTE = "https://api.adsbdb.com/v0/callsign/{}"


def nearest(data: dict, lat: float, lon: float) -> dict | None:
    best = None
    for s in data.get("states") or []:
        try:
            if s[8] or s[5] is None or s[6] is None:
                continue                                   # on the ground, or no position
            d = math.hypot((s[6] - lat) * 111.0, (s[5] - lon) * 111.0 * math.cos(math.radians(lat)))
            alt = s[13] if s[13] is not None else s[7]
            plane = {"callsign": str(s[1] or "").strip(), "km": d, "alt_ft": alt * 3.281 if alt is not None else None,
                     "climb": s[11]}
        except (IndexError, TypeError):
            continue
        if plane["callsign"] and (best is None or d < best["km"]):
            best = plane
    return best


def place(a: dict) -> str:
    return str(a.get("municipality") or a.get("name") or a.get("iata_code") or "").upper()


def plane_grid(p: dict, route: dict | None):
    airline = str(((route or {}).get("airline") or {}).get("name") or "").upper()
    digits = "".join(ch for ch in p["callsign"][3:] if ch.isdigit())
    name = f"{airline} {digits}" if airline and digits and len(airline) + len(digits) < 22 else p["callsign"]
    lines = ["{blue} OVERHEAD NOW", name]
    if route and route.get("origin") and route.get("destination"):
        lines += [place(route["origin"])[:22], "TO " + place(route["destination"])[:19]]
    if p["alt_ft"] is not None:
        trend = "CLIMBING" if (p["climb"] or 0) > 2 else "DESCENDING" if (p["climb"] or 0) < -2 else ""
        lines.append(f"{round(p['alt_ft'], -2):,.0f} FT  {trend}".strip())
    return render_lines(lines).grid


class PlanesPlugin(Plugin):
    name = "planes"
    title = "Overhead now"
    about = "Planes overhead (OpenSky + adsbdb, no key)"
    options = [Opt("planes_radius", 8.0, "Kilometers around home to look", low=1, high=100)]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._last_ask = 0.0

    async def build(self):
        home = home_place(self.settings)
        if not home:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        if time.time() - self._last_ask < 60:
            return None
        self._last_ask = time.time()
        km = self.get("planes_radius")
        dlat, dlon = km / 111.0, km / (111.0 * math.cos(math.radians(home["lat"])))
        data = await self.fetch_json(STATES, {"lamin": home["lat"] - dlat, "lamax": home["lat"] + dlat,
                                              "lomin": home["lon"] - dlon, "lomax": home["lon"] + dlon})
        p = nearest(data, home["lat"], home["lon"])
        if not p:
            return None
        route = None
        try:
            r = await self.fetch_json(ROUTE.format(p["callsign"]), ttl=86400)
            route = (r.get("response") or {}).get("flightroute") if isinstance(r.get("response"), dict) else None
        except Exception:  # noqa: BLE001  an unknown callsign is a 404: show the plane without a route
            pass
        return plane_grid(p, route)
