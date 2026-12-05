"""Delta One fares 2 to 8 weeks out, from Google Flights via SerpApi: Asia, Europe and the islands
from Minneapolis by default, only itineraries whose long flights are real Delta One (lie-flat).

  {red} DELTA ONE: EUROPE           {red} BEST DELTA ONE DEAL
  AMSTERDAM DEC 18 $3450                MSP-OGG
  PARIS     DEC 21 $3880              DEC 19 - DEC 26
  DUBLIN    DEC 19 $4120             $2,890 ROUND TRIP
  LONDON    DEC 22 $4210               TYPICAL PRICE
  LISBON    DEC 20 $4390

How it works, per city: a calendar search finds the cheapest Delta business-class round trip
leaving 14 to 56 days out; then a flight search for those dates checks the actual flights and
keeps the cheapest itinerary where every flight longer than three hours is Delta One: operated by
Delta with a lie-flat seat (or on a Delta widebody, where the front cabin is Delta One). Google's
"business" also includes Delta's domestic First recliners, which most Hawaii flights have; those
are left out. Cities with no Delta One itinerary in that window don't appear.

On the board: a page for each region (Asia, Europe, the islands), each its five cheapest cities,
then the best deal of all, back to back. A region with nothing that qualifies is left out. Delta
doesn't fly to Fiji or Tahiti, so the islands are Hawaii.

Two searches per city per check. The hub works out how often it can check without going over
your SerpApi plan (250 searches a month free): thirteen cities is every four days.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re

from ..fmt import month_day
from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin, Screens

API = "https://serpapi.com/search.json"
# (region, setting, default cities): one board page each, in this order
REGIONS = [
    ("ASIA", "flights_asia", "HND:TOKYO,ICN:SEOUL,PVG:SHANGHAI,MNL:MANILA"),
    ("EUROPE", "flights_europe", "LHR:LONDON,CDG:PARIS,AMS:AMSTERDAM,DUB:DUBLIN,LIS:LISBON,BCN:BARCELONA"),
    ("ISLANDS", "flights_islands", "OGG:MAUI,HNL:HONOLULU,KOA:KONA"),
]
WIDEBODIES = re.compile(r"A330|A339|A350|A359|767|777|787", re.I)
LIE_FLAT = re.compile(r"lie.?flat", re.I)
LONG_LEG = 180                       # minutes; shorter hops may be in domestic First
PER_PAGE = 5
LEVELS = {"low": "LOW FOR THIS ROUTE", "typical": "TYPICAL PRICE", "high": "HIGH FOR THIS ROUTE"}
log = logging.getLogger("vbhub.flights")


def parse_places(spec: str) -> list[tuple[str, str]]:
    out = []
    for part in spec.split(","):
        code, _, name = part.strip().partition(":")
        if code.strip():
            out.append((code.strip().upper(), (name.strip() or code.strip()).upper()))
    return out


def day_label(iso: str) -> str:
    return month_day(dt.date.fromisoformat(iso))


def cheapest(prices: list[dict], first: dt.date, last: dt.date) -> dict | None:
    """The lowest-priced round trip whose outbound date falls in [first, last]."""
    best = None
    for p in prices:
        try:
            out = dt.date.fromisoformat(str(p["outbound_date"]))
            price = float(p["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if first <= out <= last and (best is None or price < best["price"]):
            best = {"outbound": out.isoformat(), "return": p.get("return_date"), "price": price}
    return best


def delta_one(leg: dict) -> bool:
    """A Delta-operated flight with a lie-flat seat, or on a Delta widebody (Delta One up front)."""
    operator = f"{leg.get('airline', '')} {leg.get('plane_and_crew_by', '')}".lower()
    if "delta" not in operator or re.search(r"operated by (?!delta)", operator):
        return False
    if any(LIE_FLAT.search(str(x)) for x in leg.get("extensions") or []):
        return True
    return bool(WIDEBODIES.search(str(leg.get("airplane") or "")))


def qualifies(legs: list[dict], rule: str = "long") -> bool:
    must = legs if rule == "all" else [x for x in legs if int(x.get("duration") or 0) > LONG_LEG]
    return bool(must) and all(delta_one(x) for x in must)


def itinerary(data: dict, rule: str = "long") -> dict | None:
    """The cheapest Delta One itinerary from a Google Flights search: route, stops, price, price level."""
    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    options = [o for o in options if o.get("price") and o.get("flights") and qualifies(o["flights"], rule)]
    if not options:
        return None
    o = min(options, key=lambda x: x["price"])
    legs = o["flights"]
    route = [legs[0]["departure_airport"]["id"]] + [leg["arrival_airport"]["id"] for leg in legs]
    level = ((data.get("price_insights") or {}).get("price_level") or "").lower()
    return {"route": route, "stops": len(legs) - 1, "price": o["price"], "level": level}


def list_grid(label: str, region: str, rows: list[dict]):
    lines = [f"{{red}} {label}: {region}"]
    for r in rows[:PER_PAGE]:
        price, when = f"${round(r['price'])}", day_label(r["outbound"])
        room = 22 - len(price) - len(when) - 2               # name, space, date, space, price
        lines.append(lr(f"{r['name'][:room]:<{min(10, room)}} {when}", price))
    return render_lines(lines, align="left").grid


def detail_grid(label: str, r: dict):
    it = r.get("detail") or {}
    route = it.get("route") or [r["origin"], r["code"]]
    path = "-".join(route) if len(route) <= 4 else f"{route[0]}-{route[-1]}"     # the route says it all
    when = day_label(r["outbound"]) + (f" - {day_label(r['return'])}" if r.get("return") else "")
    lines = ["{red} BEST " + label + " DEAL", path[:22], when,
             f"${round(it.get('price') or r['price']):,} ROUND TRIP", LEVELS.get(it.get("level"), "")]
    return render_lines(lines).grid


class FlightsPlugin(Plugin):
    name = "flights"
    title = "Delta One deals"
    about = "Delta One fares 2-8 weeks out (Google Flights via SerpApi; free key at serpapi.com)"
    options = [
        Opt("serpapi_key", None, "", kind="secret"),
        Opt("serpapi_monthly", 250, "Your plan's searches per month; checks are spaced to stay under it", low=30),
        Opt("flights_from", "MSP", "Airport code"),
        *[Opt(setting, cities, f"{region.title()} page: CODE:NAME, comma-separated (blank = no "
              f"{region.lower()} page)", blank="") for region, setting, cities in REGIONS],
        Opt("flights_delta_one", "long", "long: every flight over 3 hours must be Delta One; all: every flight "
            "(mostly nonstops)", choices=("long", "all")),
        Opt("flights_nights", 7, "Nights per trip", low=1, high=30),
        Opt("flights_days", (14, 56), "How far out the departure can be, in days", kind="range"),
        Opt("flights_alert_under", 0.0, "Interrupt once when a city drops below this round-trip price (0 = off)",
            low=0),
    ]
    default_interval = 3600              # how often to see whether a check is due

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.key = self.get("serpapi_key")
        self.origin = self.get("flights_from").upper()
        self.regions = {region: parse_places(self.get(setting)) for region, setting, _ in REGIONS}
        self.places = [(code, name, region) for region, cities in self.regions.items() for code, name in cities]
        self.rule = self.get("flights_delta_one")
        self.label = "DELTA ONE"
        self.nights = self.get("flights_nights")
        self.days = self.get("flights_days")
        self.alert_under = self.get("flights_alert_under")
        monthly = self.get("serpapi_monthly") - 10                 # keep a little in reserve
        self.every = max(1, math.ceil(2 * len(self.places) * 30 / monthly))   # days between checks

    def _base(self) -> dict:
        # Delta, business class (Delta One, plus domestic First, which the Delta One check removes)
        return {"api_key": self.key, "departure_id": self.origin, "travel_class": 3,
                "include_airlines": "DL", "currency": "USD", "hl": "en", "gl": "us"}

    async def city(self, code: str, name: str, region: str, first: dt.date, last: dt.date) -> dict | None:
        """Cheapest dates from the calendar, then the cheapest Delta One itinerary on those dates."""
        data = await self.fetch_json(API, {**self._base(), "engine": "google_flights_calendar",
                                           "arrival_id": code, "type": 1, "round_trip_days": self.nights,
                                           "date_range_start": first.isoformat(),
                                           "date_range_end": last.isoformat()}, ttl=3600)
        best = cheapest(data.get("prices") or [], first, last)
        if not best or not best.get("return"):
            return None
        data = await self.fetch_json(API, {**self._base(), "engine": "google_flights", "arrival_id": code,
                                           "type": 1, "sort_by": 2, "outbound_date": best["outbound"],
                                           "return_date": best["return"]}, ttl=3600)
        it = itinerary(data, self.rule)
        if not it:
            return None
        return {"code": code, "name": name, "region": region, "origin": self.origin, **best, "price": it["price"],
                "detail": it}

    async def refresh(self) -> list[dict]:
        today = self.today()
        first, last = today + dt.timedelta(days=self.days[0]), today + dt.timedelta(days=self.days[1])
        rows = []
        for code, name, region in self.places:
            try:
                r = await self.city(code, name, region, first, last)
            except Exception as e:  # noqa: BLE001
                log.warning("flights: %s failed: %s", code, e)
                continue
            if r:
                rows.append(r)
        rows.sort(key=lambda r: r["price"])
        self.kv_set("checked", {"day": today.isoformat(), "rows": rows, "cities": self._cities()})
        return rows

    def _cities(self) -> list[str]:
        return sorted(code for code, _, _ in self.places)

    def due(self) -> bool:
        checked = self.kv("checked") or {}
        last = checked.get("day")
        same = checked.get("cities") == self._cities()               # a new city list checks right away
        if last and same and (self.today() - dt.date.fromisoformat(last)).days < self.every:
            return False
        return self.now().hour >= 6                                   # check in the morning, not overnight

    async def watch(self):
        if not self.key or not self.places or not self.due():
            return None
        rows = await self.refresh()
        if self.alert_under <= 0:
            return None
        told = self.kv("alerted", {})
        for r in rows:
            if r["price"] < self.alert_under and told.get(r["code"]) != r["outbound"]:
                told[r["code"]] = r["outbound"]
                self.kv_set("alerted", told)
                await self.alert(f"{self.label} deal: {r['name'].title()}",
                                 f"${round(r['price']):,} round trip, leaving {day_label(r['outbound']).title()}")
                return Message(grid=detail_grid(self.label, r), priority=PRIORITIES["normal"], hold_seconds=300,
                               ttl_seconds=6 * 3600, key=f"flights:{r['code']}")
        return None

    async def build(self):
        if not self.key:
            raise ValueError("set VBHUB_SERPAPI_KEY (free at serpapi.com)")
        rows = (self.kv("checked") or {}).get("rows") or []
        if not rows:
            return None                                   # the first check runs from watch()
        where = {code: region for code, _, region in self.places}
        pages = [list_grid(self.label, region, mine) for region in self.regions
                 if (mine := [r for r in rows if (r.get("region") or where.get(r["code"])) == region])]
        return Screens(*pages, detail_grid(self.label, rows[0]))     # each region's page, then the best deal
