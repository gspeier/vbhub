"""Significant earthquakes around the world this week, from the USGS (free, no key).

  {orange} EARTHQUAKES
  M7.1 TONGA          2D
  M6.4 NORTHERN PERU  4D
  M5.9 HOKKAIDO       6D

USGS's "significant" list weighs size and impact (how many felt it, damage, tsunami); quiet weeks
fall back to the biggest M5.5+ quakes. A new quake of magnitude 7 or more, or one with a tsunami
alert, interrupts once.
"""
from __future__ import annotations

import datetime as dt
import re

from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

FEED = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{}.geojson"


def short_place(place: str) -> str:
    """'45 km SSW of Hachinohe, Japan' -> 'HACHINOHE, JAPAN'; keeps 18 cells at most."""
    place = re.sub(r"^\s*\d+\s*km\s+[NSEW]{1,3}\s+of\s+", "", place or "", flags=re.I).strip()
    place = place.upper().replace(" REGION", "")
    if len(place) > 15 and "," in place:
        place = place.split(",")[-1].strip() if len(place.split(",")[0]) > 15 else place.split(",")[0]
    return place[:15]


def ago(ms: int, now: dt.datetime) -> str:
    secs = (now - dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)).total_seconds()
    if secs < 3600:
        return f"{max(1, int(secs // 60))}M"
    if secs < 86400:
        return f"{int(secs // 3600)}H"
    return f"{int(secs // 86400)}D"


def quakes(data: dict) -> list[dict]:
    out = []
    for f in data.get("features") or []:
        p = f.get("properties") or {}
        if p.get("mag") is None or p.get("type", "earthquake") != "earthquake":
            continue
        out.append({"id": f.get("id"), "mag": float(p["mag"]), "place": str(p.get("place") or ""),
                    "time": int(p.get("time") or 0), "tsunami": bool(p.get("tsunami"))})
    return out


def quake_grid(items: list[dict], now: dt.datetime, head: str = "{orange} EARTHQUAKES"):
    lines = [head]
    for q in items[:5]:
        lines.append(lr(f"M{q['mag']:.1f} {short_place(q['place'])}", ago(q["time"], now)))
    return render_lines(lines, align="left").grid


class QuakesPlugin(Plugin):
    name = "quakes"
    title = "Earthquakes"
    about = "Earthquakes worldwide (USGS, no key)"
    options = [Opt("quakes_alert", 7.0, "Interrupt for this magnitude or more, or a tsunami alert; 0 = off", low=0)]
    default_interval = 900

    async def recent(self) -> list[dict]:
        items = quakes(await self.fetch_json(FEED.format("significant_week"), ttl=900))
        if len(items) < 2:
            seen = {q["id"] for q in items}
            big = [q for q in quakes(await self.fetch_json(FEED.format("4.5_week"), ttl=900))
                   if q["mag"] >= 5.5 and q["id"] not in seen]
            items += sorted(big, key=lambda q: -q["mag"])[: 3 - len(items)]
        return sorted(items, key=lambda q: -q["time"])

    async def build(self):
        items = await self.recent()
        return quake_grid(items, self.now()) if items else None

    async def watch(self):
        at = self.get("quakes_alert")
        if at <= 0:
            return None
        data = quakes(await self.fetch_json(FEED.format("significant_day"), ttl=300))
        done = self.kv("alerted", [])
        for q in data:
            if q["id"] in done or not (q["mag"] >= at or q["tsunami"]):
                continue
            self.kv_set("alerted", (done + [q["id"]])[-50:])
            lines = ["{red} EARTHQUAKE", f"MAGNITUDE {q['mag']:.1f}", short_place(q["place"]),
                     f"{ago(q['time'], self.now())} AGO", "TSUNAMI ALERT ISSUED" if q["tsunami"] else ""]
            return Message(grid=render_lines(lines).grid, priority=PRIORITIES["normal"], hold_seconds=300,
                           ttl_seconds=3 * 3600, key=f"quake:{q['id']}")
        return None
