"""Delta One fares 2 to 8 weeks out, from Google Flights via SerpApi: Europe and Hawaii from
Minneapolis by default, only itineraries whose long flights are real Delta One (lie-flat).

  {red} DELTA ONE 1/2  7 NTS        {red} BEST DELTA ONE DEAL
  MAUI      DEC 19 $2890                MSP-OGG
  AMSTERDAM DEC 18 $3450              DEC 19 - DEC 26
  PARIS     DEC 21 $3880             $2,890 ROUND TRIP
  DUBLIN    DEC 19 $4120               TYPICAL PRICE
  LONDON    DEC 22 $4210

How it works, per city: a calendar search finds the cheapest Delta business-class round trip
leaving 14 to 56 days out; then a flight search for those dates checks the actual flights and
keeps the cheapest itinerary where every flight longer than three hours is Delta One: operated by
Delta with a lie-flat seat (or on a Delta widebody, where the front cabin is Delta One). Google's
"business" also includes Delta's domestic First recliners, which most Hawaii flights have; those
are left out. Cities with no Delta One itinerary in that window don't appear.

On the board: page 1 of the list, then the other pages and the best deal right after it, one
screen per rotation turn, so the whole set plays together.

Two searches per city per check. The hub works out how often it can check without going over
your SerpApi plan (250 searches a month free): nine cities is every three days.

  VBHUB_SERPAPI_KEY=...                 free at serpapi.com
  VBHUB_SERPAPI_MONTHLY=250             your plan's searches per month
  VBHUB_FLIGHTS_FROM=MSP
  VBHUB_FLIGHTS_TO=LHR:LONDON,CDG:PARIS,AMS:AMSTERDAM,DUB:DUBLIN,LIS:LISBON,BCN:BARCELONA,
                   OGG:MAUI,HNL:HONOLULU,KOA:KONA
  VBHUB_FLIGHTS_DELTA_ONE=long          long: every flight over 3 hours is Delta One (a short hop to a
                                        hub in First is fine); all: every flight, so mostly nonstops
  VBHUB_FLIGHTS_NIGHTS=7
  VBHUB_FLIGHTS_DAYS=14-56              how far out the departure can be, in days
  VBHUB_FLIGHTS_ALERT_UNDER=0           interrupt once when a city drops below this price (0 = off)
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re

from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

API = "https://serpapi.com/search.json"
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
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
    d = dt.date.fromisoformat(iso)
    return f"{MONTHS[d.month - 1]} {d.day}"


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


def list_grid(label: str, nights: int, rows: list[dict], page: int = 1, pages: int = 1):
    head = label + (f" {page}/{pages}" if pages > 1 else "")
    lines = [lr("{red} " + head, f"{nights} NIGHTS" if pages == 1 else f"{nights} NTS")]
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
    default_interval = 3600              # how often to see whether a check is due

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        o = self.settings.opt
        self.key = o("serpapi_key")
        self.origin = str(o("flights_from", "MSP")).upper()
        self.places = parse_places(str(o("flights_to", "LHR:LONDON,CDG:PARIS,AMS:AMSTERDAM,DUB:DUBLIN,"
                                                        "LIS:LISBON,BCN:BARCELONA,OGG:MAUI,HNL:HONOLULU,"
                                                        "KOA:KONA")))
        self.rule = "all" if str(o("flights_delta_one", "long")).lower() == "all" else "long"
        self.label = "DELTA ONE"
        self.nights = int(o("flights_nights", 7))
        lo, _, hi = str(o("flights_days", "14-56")).partition("-")
        self.days = (int(lo), int(hi or lo))
        self.alert_under = float(o("flights_alert_under", 0))
        monthly = max(30, int(o("serpapi_monthly", 250)) - 10)          # keep a little in reserve
        self.every = max(1, math.ceil(2 * len(self.places) * 30 / monthly))   # days between checks
        self._next: list = []             # the rest of the set, handed to the rotation one at a time

    def _today(self) -> dt.date:
        return dt.datetime.now(self.settings.zone).date()

    def _base(self) -> dict:
        # Delta, business class (Delta One, plus domestic First, which the Delta One check removes)
        return {"api_key": self.key, "departure_id": self.origin, "travel_class": 3,
                "include_airlines": "DL", "currency": "USD", "hl": "en", "gl": "us"}

    async def city(self, code: str, name: str, first: dt.date, last: dt.date) -> dict | None:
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
        return {"code": code, "name": name, "origin": self.origin, **best, "price": it["price"], "detail": it}

    async def refresh(self) -> list[dict]:
        today = self._today()
        first, last = today + dt.timedelta(days=self.days[0]), today + dt.timedelta(days=self.days[1])
        rows = []
        for code, name in self.places:
            try:
                r = await self.city(code, name, first, last)
            except Exception as e:  # noqa: BLE001
                log.warning("flights: %s failed: %s", code, e)
                continue
            if r:
                rows.append(r)
        rows.sort(key=lambda r: r["price"])
        self.kv_set("checked", {"day": today.isoformat(), "rows": rows})
        return rows

    def due(self) -> bool:
        last = (self.kv("checked") or {}).get("day")
        if last and (self._today() - dt.date.fromisoformat(last)).days < self.every:
            return False
        return dt.datetime.now(self.settings.zone).hour >= 6          # check in the morning, not overnight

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

    def follow_up(self):
        """The next screen of the set (page 2, ..., then the best deal); the rotation shows it next."""
        return self._next.pop(0) if self._next else None

    async def build(self):
        if not self.key:
            raise ValueError("set VBHUB_SERPAPI_KEY (free at serpapi.com)")
        rows = (self.kv("checked") or {}).get("rows") or []
        if not rows:
            return None                                   # the first check runs from watch()
        pages = [rows[i:i + PER_PAGE] for i in range(0, len(rows), PER_PAGE)]
        screens = [list_grid(self.label, self.nights, p, n + 1, len(pages)) for n, p in enumerate(pages)]
        screens.append(detail_grid(self.label, rows[0]))
        self._next = screens[1:]
        return screens[0]
