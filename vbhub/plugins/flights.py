"""Business-class fares 2 to 4 weeks out, from Google Flights via SerpApi. Defaults: Delta One
from Minneapolis to London, Paris, Amsterdam and a few cities that are often cheaper.

  {red} DELTA ONE   7 NIGHTS        {red} BEST DELTA ONE DEAL
  DUBLIN    DEC 19 $3120           MSP-JFK-DUB  1 STOP
  AMSTERDAM DEC 18 $3450                 DUBLIN
  PARIS     DEC 21 $3880              DEC 19 - DEC 26
  BARCELONA DEC 22 $4010             $3,120 ROUND TRIP
  LONDON    DEC 22 $4210               TYPICAL PRICE

The list is cheapest first: for each city, the cheapest round trip leaving 14 to 28 days from
today and staying VBHUB_FLIGHTS_NIGHTS nights. Then the best deal in detail: route, stops, dates,
and whether Google calls the price low, typical or high for that route.

Prices are checked once a day (one calendar search per city, plus one for the best deal's
details), which keeps six cities inside SerpApi's free plan of 250 searches a month.

  VBHUB_SERPAPI_KEY=...                 free at serpapi.com
  VBHUB_FLIGHTS_FROM=MSP
  VBHUB_FLIGHTS_TO=LHR:LONDON,CDG:PARIS,AMS:AMSTERDAM,DUB:DUBLIN,LIS:LISBON,BCN:BARCELONA
  VBHUB_FLIGHTS_AIRLINE=DL              an airline code, or SKYTEAM for the whole alliance
  VBHUB_FLIGHTS_CLASS=3                 3 business (Delta One on Delta's long-haul), 4 first, 2 premium
  VBHUB_FLIGHTS_LABEL=DELTA ONE
  VBHUB_FLIGHTS_NIGHTS=7
  VBHUB_FLIGHTS_DAYS=14-28              how far out the departure can be
  VBHUB_FLIGHTS_ALERT_UNDER=0           interrupt once when a city drops below this price (0 = off)
"""
from __future__ import annotations

import datetime as dt
import logging

from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

API = "https://serpapi.com/search.json"
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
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


def itinerary(data: dict) -> dict | None:
    """The cheapest itinerary from a Google Flights search: route, stops, price, price level."""
    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    options = [o for o in options if o.get("price") and o.get("flights")]
    if not options:
        return None
    o = min(options, key=lambda x: x["price"])
    legs = o["flights"]
    route = [legs[0]["departure_airport"]["id"]] + [leg["arrival_airport"]["id"] for leg in legs]
    level = ((data.get("price_insights") or {}).get("price_level") or "").lower()
    return {"route": route, "stops": len(legs) - 1, "price": o["price"], "level": level}


def list_grid(label: str, nights: int, rows: list[dict]):
    lines = [lr("{red} " + label, f"{nights} NIGHTS")]
    for r in rows[:5]:
        price, when = f"${round(r['price'])}", day_label(r["outbound"])
        room = 22 - len(price) - len(when) - 2               # name, space, date, space, price
        lines.append(lr(f"{r['name'][:room]:<{min(10, room)}} {when}", price))
    return render_lines(lines, align="left").grid


def detail_grid(label: str, r: dict):
    it = r.get("detail") or {}
    route = it.get("route") or [r["origin"], r["code"]]
    n = it.get("stops")
    stops = "" if n is None else "NONSTOP" if n == 0 else f"{n} STOP" + ("S" if n > 1 else "")
    path = "-".join(route) if len(route) <= 3 else f"{route[0]}-{route[-1]}"
    when = day_label(r["outbound"]) + (f" - {day_label(r['return'])}" if r.get("return") else "")
    lines = ["{red} BEST " + label + " DEAL", f"{path}  {stops}".strip()[:22], r["name"][:22], when,
             f"${round(it.get('price') or r['price']):,} ROUND TRIP", LEVELS.get(it.get("level"), "")]
    return render_lines(lines).grid


class FlightsPlugin(Plugin):
    name = "flights"
    default_interval = 3600              # how often to see whether today's check is due

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        o = self.settings.opt
        self.key = o("serpapi_key")
        self.origin = str(o("flights_from", "MSP")).upper()
        self.places = parse_places(str(o("flights_to", "LHR:LONDON,CDG:PARIS,AMS:AMSTERDAM,DUB:DUBLIN,"
                                                        "LIS:LISBON,BCN:BARCELONA")))
        self.airline = str(o("flights_airline", "DL")).upper()
        self.cabin = int(o("flights_class", 3))
        self.label = str(o("flights_label", "DELTA ONE")).upper()
        self.nights = int(o("flights_nights", 7))
        lo, _, hi = str(o("flights_days", "14-28")).partition("-")
        self.days = (int(lo), int(hi or lo))
        self.alert_under = float(o("flights_alert_under", 0))
        self._i = 0

    def _today(self) -> dt.date:
        return dt.datetime.now(self.settings.zone).date()

    def _base(self) -> dict:
        return {"api_key": self.key, "departure_id": self.origin, "travel_class": self.cabin,
                "include_airlines": self.airline, "currency": "USD", "hl": "en", "gl": "us"}

    async def refresh(self) -> list[dict]:
        """One check a day: the cheapest date per city, then details for the best deal."""
        today = self._today()
        first, last = today + dt.timedelta(days=self.days[0]), today + dt.timedelta(days=self.days[1])
        rows = []
        for code, name in self.places:
            try:
                data = await self.fetch_json(API, {**self._base(), "engine": "google_flights_calendar",
                                                   "arrival_id": code, "type": 1,
                                                   "round_trip_days": self.nights,
                                                   "date_range_start": first.isoformat(),
                                                   "date_range_end": last.isoformat()}, ttl=3600)
            except Exception as e:  # noqa: BLE001
                log.warning("flights: %s failed: %s", code, e)
                continue
            best = cheapest(data.get("prices") or [], first, last)
            if best:
                rows.append({"code": code, "name": name, "origin": self.origin, **best})
        rows.sort(key=lambda r: r["price"])
        if rows and rows[0].get("return"):
            top = rows[0]
            try:
                data = await self.fetch_json(API, {**self._base(), "engine": "google_flights",
                                                   "arrival_id": top["code"], "type": 1, "sort_by": 2,
                                                   "outbound_date": top["outbound"],
                                                   "return_date": top["return"]}, ttl=3600)
                top["detail"] = itinerary(data)
            except Exception as e:  # noqa: BLE001
                log.warning("flights: details for %s failed: %s", top["code"], e)
        self.kv_set("checked", {"day": today.isoformat(), "rows": rows})
        return rows

    async def watch(self):
        if not self.key or not self.places:
            return None
        checked = self.kv("checked") or {}
        if checked.get("day") == self._today().isoformat():
            return None
        if dt.datetime.now(self.settings.zone).hour < 6:
            return None                                   # check in the morning, not overnight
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
        screen = ("list", "detail")[self._i % 2]
        self._i += 1
        if screen == "detail":
            return detail_grid(self.label, rows[0])
        return list_grid(self.label, self.nights, rows)
