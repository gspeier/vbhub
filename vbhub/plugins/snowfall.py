"""Snow season so far vs. normal, from the National Weather Service's daily climate report.

  {white} SNOW SEASON   MSP
  SO FAR         18.2 IN
  NORMAL         22.1 IN
  3.9 IN BELOW NORMAL
  LAST YEAR      12.1 IN
  ON THE GROUND   3 IN

The report (the "CLI" product, free, no key) is issued every morning for the main climate stations.
The season runs from July 1; the screen shows from October through April.
"""
from __future__ import annotations

import re

from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin
from .nws import HEADERS

API = "https://api.weather.gov/products"


def _num(tok: str) -> float | None:
    if tok == "T":
        return 0.0                                     # a trace
    try:
        return float(tok)
    except ValueError:
        return None


def parse_cli(text: str) -> dict | None:
    """Season total, normal and last year's total from the SNOWFALL section, plus snow depth."""
    m = re.search(r"SNOWFALL \(IN\)(.*?)(?:\n\s*\n|DEGREE DAYS|\Z)", text, re.S)
    if not m:
        return None
    out: dict = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        season = re.match(r"SINCE JUL 1\s+(.*)", line)
        if season:
            vals = [_num(t) for t in season.group(1).split()]
            if vals and vals[0] is not None:
                out["total"] = vals[0]
                out["normal"] = vals[1] if len(vals) > 1 else None
                out["last_year"] = vals[3] if len(vals) > 3 else None
        depth = re.match(r"SNOW DEPTH\s+(\S+)", line)
        if depth:
            out["depth"] = _num(depth.group(1))
    return out if "total" in out else None


def _in(v: float) -> str:
    return f"{v:.1f} IN"


def snow_grid(station: str, s: dict):
    lines = [lr("{white} SNOW SEASON", station.upper()), lr("SO FAR", _in(s["total"]))]
    if s.get("normal") is not None:
        lines.append(lr("NORMAL", _in(s["normal"])))
        diff = s["total"] - s["normal"]
        if abs(diff) >= 0.1:
            lines.append(f"{abs(diff):.1f} IN {'ABOVE' if diff > 0 else 'BELOW'} NORMAL")
    if s.get("last_year") is not None:
        lines.append(lr("LAST YEAR", _in(s["last_year"])))
    if s.get("depth"):
        lines.append(lr("ON THE GROUND", f"{round(s['depth'])} IN"))
    return render_lines(lines[:6]).grid


class SnowfallPlugin(Plugin):
    name = "snowfall"
    title = "Snow season"
    about = "Snow season vs normal, from the NWS daily climate report"
    options = [Opt("snow_station", "MSP", "The report's location: MSP, DLH (Duluth), INL, STC, ORD, DEN, ...")]

    async def latest(self, station: str) -> str:
        listing = await self.fetch_json(f"{API}/types/CLI/locations/{station}", ttl=3600, headers=HEADERS)
        items = listing.get("@graph") or []
        if not items:
            raise ValueError(f"no climate report for {station!r}")
        newest = max(items, key=lambda x: str(x.get("issuanceTime") or ""))
        product = await self.fetch_json(f"{API}/{newest['id']}", ttl=3600, headers=HEADERS)
        return str(product.get("productText") or "")

    async def build(self):
        if self.now().month in (5, 6, 7, 8, 9):
            return None
        station = self.get("snow_station").upper()
        s = parse_cli(await self.latest(station))
        return snow_grid(station, s) if s else None
