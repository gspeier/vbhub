"""Delta One fares 1 to 9 months out, from Google Flights via SerpApi: Asia, Europe and the islands
from Minneapolis by default, only itineraries whose long flights are real Delta One (lie-flat).

  {red} DELTA ONE: EUROPE           {red} BEST DELTA ONE DEAL
  AMSTERDAM DEC 18 $3450                MSP-OGG
  PARIS     DEC 21 $3880              DEC 19 - DEC 26
  DUBLIN    DEC 19 $4120             $2,890 ROUND TRIP
  LONDON    DEC 22 $4210               TYPICAL PRICE
  LISBON    DEC 20 $4390

How it works, per city: a calendar search finds the cheapest Delta business-class round trips
leaving 30 to 270 days out (when Delta One sales are; close-in business fares are the highest);
then flight searches for the three cheapest dates, at least a week apart, check the actual flights
and keep the cheapest itinerary where every flight longer than three hours is Delta One: operated by
Delta with a lie-flat seat (or on a Delta widebody, where the front cabin is Delta One). Google's
"business" also includes Delta's domestic First recliners, which most Hawaii flights have; those
are left out. Cities with no Delta One itinerary in that window don't appear.

On the board: a page for each region (Asia, Europe, the islands), each its five cheapest cities,
then the best deal of all, back to back. A region with nothing that qualifies is left out. Delta
doesn't fly to Fiji or Tahiti, so the islands are Hawaii.

Checking several dates matters: Google's calendar price is the cheapest business fare on any Delta
ticket, partner flights included, so the cheapest calendar date isn't always the cheapest Delta One
date. Four searches per city per check (one calendar, three dates; VBHUB_FLIGHTS_DATES_CHECKED). The
hub works out how often it can check without going over your SerpApi plan (250 searches a month
free): thirteen cities is every seven days.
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


def cheapest_dates(prices: list[dict], first: dt.date, last: dt.date, n: int = 3, apart: int = 7) -> list[dict]:
    """The n lowest-priced round trips leaving in [first, last], at least `apart` days from each other
    (neighbouring days usually share one fare, so checking them would waste searches), cheapest first."""
    found = []
    for p in prices:
        try:
            out = dt.date.fromisoformat(str(p["outbound_date"]))
            price = float(p["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if first <= out <= last and p.get("return_date"):
            found.append({"outbound": out.isoformat(), "return": p["return_date"], "price": price})
    picked: list[dict] = []
    for f in sorted(found, key=lambda f: (f["price"], f["outbound"])):
        day = dt.date.fromisoformat(f["outbound"])
        if all(abs((day - dt.date.fromisoformat(x["outbound"])).days) >= apart for x in picked):
            picked.append(f)
            if len(picked) == n:
                break
    return picked


def cheapest(prices: list[dict], first: dt.date, last: dt.date) -> dict | None:
    """The lowest-priced round trip whose outbound date falls in [first, last]."""
    best = cheapest_dates(prices, first, last, n=1)
    return best[0] if best else None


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
    about = "Delta One fares 1-9 months out (Google Flights via SerpApi; free key at serpapi.com)"
    options = [
        Opt("serpapi_key", None, "", kind="secret"),
        Opt("serpapi_monthly", 250, "Your plan's searches per month; checks are spaced to stay under it", low=30),
        Opt("flights_from", "MSP", "Airport code"),
        *[Opt(setting, cities, f"{region.title()} page: CODE:NAME, comma-separated (blank = no "
              f"{region.lower()} page)", blank="") for region, setting, cities in REGIONS],
        Opt("flights_delta_one", "long", "long: every flight over 3 hours must be Delta One; all: every flight "
            "(mostly nonstops)", choices=("long", "all")),
        Opt("flights_nights", 7, "Nights per trip", low=1, high=30),
        Opt("flights_days", (30, 270), "How far out the departure can be, in days (Delta One sales are "
            "for travel months ahead; close-in fares are the highest)", kind="range"),
        Opt("flights_dates_checked", 3, "How many of the cheapest dates to check for Delta One per city "
            "(each is a search; more finds cheaper fares but checks less often)", low=1, high=6),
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
        self.dates_checked = self.get("flights_dates_checked")
        self.alert_under = self.get("flights_alert_under")
        monthly = self.get("serpapi_monthly") - 10                 # keep a little in reserve
        if "business" in (self.settings.plugins or []):            # the business-class screen's share
            monthly -= self.get("business_searches")
        monthly = max(monthly, 10)
        per_check = (1 + self.dates_checked) * len(self.places)     # a calendar, then each date, per city
        self.every = max(1, math.ceil(per_check * 30 / monthly))   # days between checks

    def _base(self) -> dict:
        # Delta, business class (Delta One, plus domestic First, which the Delta One check removes)
        return {"api_key": self.key, "departure_id": self.origin, "travel_class": 3,
                "include_airlines": "DL", "currency": "USD", "hl": "en", "gl": "us"}

    async def city(self, code: str, name: str, region: str, first: dt.date, last: dt.date) -> dict | None:
        """The cheapest dates from the calendar, then the cheapest Delta One itinerary across those dates."""
        data = await self.fetch_json(API, {**self._base(), "engine": "google_flights_calendar",
                                           "arrival_id": code, "type": 1, "round_trip_days": self.nights,
                                           "date_range_start": first.isoformat(),
                                           "date_range_end": last.isoformat()}, ttl=3600)
        prices = data.get("prices") or []
        dates = cheapest_dates(prices, first, last, self.dates_checked)
        covered = max((str(p.get("outbound_date")) for p in prices), default="")
        if covered and covered < (last - dt.timedelta(days=30)).isoformat():
            log.info("flights: %s calendar only reached %s", code, covered)      # Google stopped short
        best = None
        for d in dates:
            data = await self.fetch_json(API, {**self._base(), "engine": "google_flights", "arrival_id": code,
                                               "type": 1, "sort_by": 2, "outbound_date": d["outbound"],
                                               "return_date": d["return"]}, ttl=3600)
            it = itinerary(data, self.rule)
            if it and (best is None or it["price"] < best["detail"]["price"]):
                best = {**d, "detail": it}
        if not best:
            return None
        return {"code": code, "name": name, "region": region, "origin": self.origin, **best,
                "price": best["detail"]["price"]}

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
        self.kv_set("checked", {"day": today.isoformat(), "rows": rows, "cities": self._cities(), "how": self._how()})
        return rows

    def _cities(self) -> list[str]:
        return sorted(code for code, _, _ in self.places)

    def _how(self) -> str:
        """The search settings; changing any of them makes the next check run right away."""
        return f"{self.origin}|{self.days[0]}-{self.days[1]}|{self.dates_checked}|{self.nights}|{self.rule}"

    def due(self) -> bool:
        checked = self.kv("checked") or {}
        last = checked.get("day")
        same = checked.get("cities") == self._cities() and checked.get("how") == self._how()   # changed: check now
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
