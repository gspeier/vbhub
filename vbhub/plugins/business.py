"""The four cheapest business-class round trips from Minneapolis to anywhere long-haul, on any airline,
from Google Travel Explore via SerpApi (the same free key as the Delta One deals).

  {orange} BUSINESS FROM MSP
  LISBON  TP MAR 3 $2140
  DUBLIN  EI FEB 9 $2310
  BOGOTA  AV APR 2 $2480
  TOKYO   NH MAY 6 $3950
  ANY AIRLINE   7 NIGHTS

Each row: the city, the airline's two-letter code, the departure date and the round-trip price.
Google Travel Explore looks across the next six months for a one-week stay. One search per region
(Europe, Asia and South America by default; Africa and Oceania can be added), and only long-haul
places count: nothing in the US, Canada, Mexico, Central America or the Caribbean, and nothing
closer than about 3,000 km.

Searches come out of the same SerpApi plan as the Delta One deals; this screen takes a fixed share
(VBHUB_BUSINESS_SEARCHES a month, default 30) and the Delta One deals get the rest.
"""
from __future__ import annotations

import datetime as dt
import logging
import math

from ..fmt import board_text, month_day
from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin

API = "https://serpapi.com/search.json"
# Google's ids (kgmids) for each region
AREAS = {"europe": "/m/02j9z", "asia": "/m/0j0k", "south america": "/m/06n3y", "africa": "/m/0dg3n1",
         "oceania": "/m/05nrg"}
NEAR = {"united states", "usa", "puerto rico", "us virgin islands", "u.s. virgin islands", "guam", "canada", "mexico",
        "bahamas", "the bahamas", "bermuda", "cuba", "jamaica", "haiti", "dominican republic", "cayman islands",
        "turks and caicos islands", "british virgin islands", "anguilla", "antigua and barbuda", "saint kitts and nevis",
        "st. kitts and nevis", "montserrat", "guadeloupe", "dominica", "martinique", "saint lucia", "st. lucia",
        "saint vincent and the grenadines", "st. vincent and the grenadines", "barbados", "grenada",
        "trinidad and tobago", "aruba", "curaçao", "curacao", "sint maarten", "saint martin", "st. martin",
        "saint barthélemy", "st. barts", "caribbean netherlands", "bonaire", "belize", "guatemala", "honduras",
        "el salvador", "nicaragua", "costa rica", "panama"}
MIN_KM = 3000
ROWS = 4
log = logging.getLogger("vbhub.business")


def km_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la1, lo1), (la2, lo2) = [(math.radians(x), math.radians(y)) for x, y in (a, b)]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def long_haul(d: dict, home: tuple[float, float] | None) -> bool:
    if str(d.get("country") or "").strip().lower() in NEAR:
        return False
    gps = d.get("gps_coordinates") or {}
    if home and gps.get("latitude") is not None and gps.get("longitude") is not None:
        return km_between(home, (float(gps["latitude"]), float(gps["longitude"]))) >= MIN_KM
    return True


def deals(results: list[dict], home: tuple[float, float] | None, n: int = ROWS) -> list[dict]:
    """The n cheapest long-haul places across every region's results, one row per city."""
    best: dict[str, dict] = {}
    for d in results:
        try:
            price = float(d["flight_price"])
            name = str(d["name"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if not name or not d.get("start_date") or not long_haul(d, home):
            continue
        key = board_text(name).upper()                     # accents folded (Bogota)
        if key not in best or price < best[key]["price"]:
            best[key] = {"name": key, "country": d.get("country"), "price": price,
                         "airline": str(d.get("airline_code") or "").upper()[:2], "airline_name": d.get("airline"),
                         "outbound": d["start_date"], "return": d.get("end_date"),
                         "airport": (d.get("destination_airport") or {}).get("code")}
    return sorted(best.values(), key=lambda r: r["price"])[:n]


def grid(rows: list[dict], origin: str, nights: str):
    lines = ["{orange} BUSINESS FROM " + origin]
    for r in rows:
        right = f"{r['airline']} {month_day(dt.date.fromisoformat(r['outbound']))} ${round(r['price'])}".strip()
        lines.append(lr(r["name"][:21 - len(right)], right))
    lines += [""] * (ROWS - len(rows))
    lines.append(lr("ANY AIRLINE", nights))
    return render_lines(lines, align="left").grid


class BusinessPlugin(Plugin):
    name = "business"
    title = "Business class deals"
    about = ("The 4 cheapest business-class round trips from home to long-haul places, any airline "
             "(Google Travel Explore via SerpApi; uses VBHUB_SERPAPI_KEY)")
    options = [
        Opt("business_regions", ("europe", "asia", "south america"), "Regions to search, one search each: "
            "europe, asia, south america, africa, oceania", kind="list"),
        Opt("business_searches", 30, "SerpApi searches a month for this screen; the Delta One deals get the rest "
            "of VBHUB_SERPAPI_MONTHLY", low=1),
        Opt("business_stay", "week", "Trip length Google looks for: weekend, week or two weeks",
            choices=("weekend", "week", "two weeks")),
    ]
    default_interval = 3600              # how often to see whether a check is due

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.key = self.get("serpapi_key")
        self.origin = self.get("flights_from").upper()
        bad = [r for r in self.get("business_regions") if r.lower() not in AREAS]
        if bad:
            from ..options import SettingError
            raise SettingError(f"VBHUB_BUSINESS_REGIONS: don't know {', '.join(bad)} (use {', '.join(AREAS)})")
        self.regions = [r.lower() for r in self.get("business_regions")]
        self.every = max(1, math.ceil(len(self.regions) * 30 / self.get("business_searches")))   # days between checks
        self.stay = self.get("business_stay")

    def _home(self) -> tuple[float, float] | None:
        lat, lon = self.get("weather_lat"), self.get("weather_lon")
        return (float(lat), float(lon)) if lat is not None and lon is not None else None

    async def refresh(self) -> list[dict]:
        results: list[dict] = []
        for region in self.regions:
            try:
                data = await self.fetch_json(API, {
                    "api_key": self.key, "engine": "google_travel_explore", "departure_id": self.origin,
                    "arrival_area_id": AREAS[region], "travel_class": 3, "travel_mode": 1,
                    "travel_duration": {"weekend": 1, "week": 2, "two weeks": 3}[self.stay],
                    "currency": "USD", "hl": "en", "gl": "us"}, ttl=3600)
            except Exception as e:  # noqa: BLE001  one region failing shouldn't lose the others
                log.warning("business: %s failed: %s", region, e)
                continue
            results += data.get("destinations") or []
        rows = deals(results, self._home())
        how = f"{self.origin}|{','.join(self.regions)}|{self.stay}"
        self.kv_set("checked", {"day": self.today().isoformat(), "rows": rows, "how": how})
        return rows

    def due(self) -> bool:
        checked = self.kv("checked") or {}
        how = f"{self.origin}|{','.join(self.regions)}|{self.stay}"
        last = checked.get("day")
        if last and checked.get("how") == how and (self.today() - dt.date.fromisoformat(last)).days < self.every:
            return False
        return self.now().hour >= 6                                   # check in the morning, not overnight

    async def watch(self):
        if self.key and self.regions and self.due():
            await self.refresh()
        return None

    async def build(self):
        if not self.key:
            raise ValueError("set VBHUB_SERPAPI_KEY (free at serpapi.com)")
        rows = (self.kv("checked") or {}).get("rows") or []
        if not rows:
            return None                                   # the first check runs from watch()
        nights = {"weekend": "WEEKEND", "week": "7 NIGHTS", "two weeks": "14 NIGHTS"}[self.stay]
        return grid(rows, self.origin, nights)
