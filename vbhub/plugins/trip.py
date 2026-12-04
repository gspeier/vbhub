"""Trip mode, driven by the family Google Calendar (the same secret iCal address as `calendar`).

How trips are recognized:
  Trip     an event tagged #trip (title or description) spanning the trip's dates
  Stops    events inside the trip's dates that are tagged #stay, OR are all-day with a location
           (e.g. "Milan, Italy"), OR are Gmail hotel bookings ("Stay at Hotel X" + address).
           Timed events with an address (dinners, tours) are not stops.
           The city comes from the location if there is one, otherwise from the title.
  Flights  events from the day before to the day after the trip that are tagged #flight,
           OR have a flight number and route ("DL 170 MSP-CDG"), OR are Gmail flight
           bookings ("Flight to Paris (AF 64)"). Departure time is shown in the departure
           city's time zone.

Overlapping trips (e.g. a kid away while you're on another trip): give each trip a "who" tag in its
title, like "Chicago #trip #alex", and put the same tag on that trip's stops and flights
("Chicago #stay #alex"). Untagged stops and flights go to the trip(s) without a who tag; if every
trip covering those dates has one, they go to all of them, since there's no way to tell.

Screens rotate through every trip that's under way or within its countdown window. When more than
one is under way, each screen is labeled with the trip's name.

Screens: within VBHUB_TRIP_COUNTDOWN_DAYS (default 60) of the trip, a big countdown and the
route with dates. During it: where you are, local time there vs home, the weather there,
day N of M, and what's next. On flight days: the flight.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events

from ..fmt import clock as fmt_time, month_day
from ..options import Opt
from ..render import countdown_grid, lr, render_lines
from .calendar import _CalendarBase
from .weather import CONDITIONS, URL as WEATHER_URL

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
AIRLINE_FLIGHT = re.compile(r"\b([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\b")
ROUTE = re.compile(r"\b([A-Z]{3})\s*(?:-|–|—|→|>|/|to)\s*([A-Z]{3})\b")
GMAIL_FLIGHT = re.compile(r"^flight to (.+?)(?:\s*\((.+?)\))?$", re.I)
TAG = re.compile(r"\s*#\w+")


def _clean(s: str) -> str:
    return TAG.sub("", s).strip()


def city_from_location(loc: str) -> tuple[str, str]:
    """'Hotel X, Piazza San Marco 1, 30124 Venezia VE, Italy' -> ('Venezia', 'Italy')."""
    parts = [p.strip() for p in loc.split(",") if p.strip()]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    country = parts[-1]
    idx = len(parts) - 2
    while idx >= 0:
        city = re.sub(r"\b\d{3,}\b", "", parts[idx]).strip()     # postal codes
        city = re.sub(r"\s+[A-Z]{2}$", "", city).strip()           # trailing province/state code
        if len(city) > 3 or (city and idx == 0):
            return city, country
        idx -= 1                                                   # "IL 60601" -> look one part left
    return parts[-2], country


def _span(comp) -> tuple[dt.date | dt.datetime, dt.date | dt.datetime]:
    start = comp.decoded("DTSTART")
    if comp.get("DTEND") is not None:
        end = comp.decoded("DTEND")
    elif comp.get("DURATION") is not None:
        end = start + comp.decoded("DURATION")
    else:
        end = start + (dt.timedelta(days=1) if not isinstance(start, dt.datetime) else dt.timedelta(hours=1))
    return start, end


def _day(v, tz) -> dt.date:
    if isinstance(v, dt.datetime):
        return (v.replace(tzinfo=tz) if v.tzinfo is None else v.astimezone(tz)).date()
    return v


def extract_trips(ics_texts: list[str], window_start: dt.date, window_end: dt.date, home_tz,
                  trip_tag="#trip", stay_tag="#stay", flight_tag="#flight", hide_tag="#private") -> list[dict]:
    comps = []
    for text in ics_texts:
        cal = icalendar.Calendar.from_ical(text)
        for c in recurring_ical_events.of(cal).between(window_start, window_end):
            summary, desc = str(c.get("SUMMARY", "") or ""), str(c.get("DESCRIPTION", "") or "")
            blob = f"{summary}\n{desc}".lower()
            if hide_tag and hide_tag in blob or str(c.get("CLASS", "")).upper() in ("PRIVATE", "CONFIDENTIAL"):
                continue
            start, end = _span(c)
            comps.append({"summary": summary, "blob": blob, "location": str(c.get("LOCATION", "") or ""),
                          "start": start, "end": end, "timed": isinstance(start, dt.datetime)})

    reserved = {t.lstrip("#") for t in (trip_tag, stay_tag, flight_tag, hide_tag)} | \
        {"countdown", "holiday", "birthday", "anniversary"}

    def who_tags(c) -> set[str]:
        """Extra tags in the title ("#alex"), used to tie stops and flights to a trip."""
        return {t for t in re.findall(r"#([a-z0-9_]+)", c["summary"].lower())
                if t not in reserved and not re.fullmatch(r"alert\d*", t)}

    trips = []
    for t in (c for c in comps if trip_tag in c["blob"]):
        t_start = _day(t["start"], home_tz)
        t_end = _day(t["end"], home_tz) - (dt.timedelta(days=1) if not t["timed"] else dt.timedelta(0))
        trips.append({"name": _clean(t["summary"]) or "TRIP", "start": t_start, "end": max(t_end, t_start),
                      "who": who_tags(t), "legs": [], "flights": []})

    def owners(c, day: dt.date, slack: int) -> list[dict]:
        covering = [t for t in trips
                    if t["start"] - dt.timedelta(days=slack) <= day <= t["end"] + dt.timedelta(days=slack)]
        tags = who_tags(c)
        if tags:
            return [t for t in covering if t["who"] & tags]
        untagged = [t for t in covering if not t["who"]]
        return untagged or covering

    for c in comps:
        if trip_tag in c["blob"]:
            continue
        c_start = _day(c["start"], home_tz)
        title = _clean(c["summary"])
        # flights
        route = ROUTE.search(c["summary"]) or ROUTE.search(c["blob"].upper())
        gm = GMAIL_FLIGHT.match(title)
        number = AIRLINE_FLIGHT.search((gm.group(2) or "") if gm and gm.group(2) else c["summary"])
        if flight_tag in c["blob"] or bool(gm) or bool(route and number):
            local = c["start"] if c["timed"] else None
            if local is not None and local.tzinfo is None:
                local = local.replace(tzinfo=home_tz)
            flight = {
                "date": (local.date() if local else c_start).isoformat(),
                "number": f"{number.group(1)} {number.group(2)}" if number else "",
                "from": route.group(1) if route else "",
                "to": route.group(2) if route else (gm.group(1).upper() if gm else ""),
                "depart": fmt_time(local) if local else "",
            }
            for t in owners(c, c_start, slack=1):
                t["flights"].append(dict(flight))
            continue
        # stops: a location only marks a stop on all-day events; a timed event with an address is
        # usually a dinner or a tour, not where you're staying.
        stay_title = re.match(r"^stay at\s+", title, re.I)
        if not (stay_tag in c["blob"] or stay_title or (c["location"] and not c["timed"])):
            continue
        if stay_title and not c["location"]:
            continue                              # a hotel name alone doesn't tell us the city
        city, country = city_from_location(c["location"]) if c["location"] else (title, "")
        if not city:
            continue
        c_end = _day(c["end"], home_tz)
        leg = {"city": city, "country": country, "arrive": c_start.isoformat(),
               "depart": max(c_end, c_start + dt.timedelta(days=1)).isoformat()}
        for t in owners(c, c_start, slack=0):
            t["legs"].append(dict(leg))

    for t in trips:
        t["legs"].sort(key=lambda l: l["arrive"])
        for a, b in zip(t["legs"], t["legs"][1:]):   # overlapping stays: leave when the next one starts
            if a["depart"] > b["arrive"]:
                a["depart"] = b["arrive"]
        t["flights"].sort(key=lambda f: f["date"])
        t["start"], t["end"] = t["start"].isoformat(), t["end"].isoformat()
        t["who"] = sorted(t["who"])
    return sorted(trips, key=lambda t: t["start"])


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s[:10])


def trip_span(trip: dict) -> tuple[dt.date, dt.date]:
    return _d(trip["start"]), _d(trip["end"])


def current_leg(trip: dict, today: dt.date) -> tuple[int, dict] | None:
    legs = trip.get("legs", [])
    for i, leg in enumerate(legs):
        if _d(leg["arrive"]) <= today < _d(leg["depart"]):
            return i, leg
    for i, leg in reversed(list(enumerate(legs))):
        if _d(leg["arrive"]) <= today <= _d(leg["depart"]):
            return i, leg
    return None


class TripPlugin(_CalendarBase):
    name = "trip"
    title = "Trip"
    about = "Trip mode (reads the family calendar; see README > trip)"
    options = [
        Opt("trip_tag", "#trip", ""),
        Opt("trip_stay_tag", "#stay", ""),
        Opt("trip_flight_tag", "#flight", ""),
        Opt("trip_countdown_days", 60, "Count down to a trip from this many days before", low=0),
        Opt("trip_home_label", "HOME", "What the local-time row calls home"),
    ]

    async def _trips(self) -> list[dict]:
        today = self.today()
        g = self.get
        return extract_trips(await self._texts(), today - dt.timedelta(days=45), today + dt.timedelta(days=400),
                             self.settings.zone, g("trip_tag").lower(), g("trip_stay_tag").lower(),
                             g("trip_flight_tag").lower(), g("calendar_hide_tag").lower())

    async def _place(self, leg: dict) -> dict:
        key = f"geo:{leg['city']}:{leg.get('country', '')}".lower()
        hit = self.kv(key)
        if hit:
            return hit
        data = await self.fetch_json(GEOCODE, {"name": leg["city"], "count": 5, "language": "en", "format": "json"}, ttl=86400)
        results = data.get("results") or []
        want = str(leg.get("country") or "").strip().lower()
        if want:
            results = [r for r in results if want in (str(r.get("country_code", "")).lower(), str(r.get("country", "")).lower())] or results
        if not results:
            raise ValueError(f"couldn't find {leg['city']}")
        r = results[0]
        place = {"lat": r["latitude"], "lon": r["longitude"], "tz": r.get("timezone")}
        self.kv_set(key, place)
        return place

    async def _weather(self, place: dict) -> str:
        units = self.get("weather_units")
        data = await self.fetch_json(WEATHER_URL, {"latitude": place["lat"], "longitude": place["lon"],
                                                   "current": "temperature_2m,weather_code",
                                                   "temperature_unit": units, "timezone": "auto"}, ttl=1800)
        cur = data.get("current") or {}
        return f"{round(cur.get('temperature_2m', 0))}° {CONDITIONS.get(int(cur.get('weather_code', -1)), '')}".strip()

    async def morning_lines(self, today: dt.date) -> list[tuple]:
        """Every trip under way: ('during', None, text). Plus the next upcoming one: ('countdown', days, name)."""
        trips = await self._trips()
        active = [t for t in trips if trip_span(t)[0] <= today <= trip_span(t)[1]]
        out = []
        for trip in active:
            start = trip_span(trip)[0]
            n = (today - start).days + 1
            if len(active) == 1:
                cur = current_leg(trip, today)
                where = cur[1]["city"].upper() if cur else trip["name"].upper()
                out.append(("during", None, f"DAY {n}: {where}"))
            else:
                out.append(("during", None, f"{trip['name'].upper()[:13]} DAY {n}"))
        nxt = next((t for t in trips if today < trip_span(t)[0]), None)
        if nxt:
            out.append(("countdown", (trip_span(nxt)[0] - today).days, nxt["name"].upper()))
        return out

    async def build(self):
        today = self.today()
        horizon = self.get("trip_countdown_days")
        trips = await self._trips()
        active = [t for t in trips if trip_span(t)[0] <= today <= trip_span(t)[1]]
        upcoming = [t for t in trips if today < trip_span(t)[0] and (trip_span(t)[0] - today).days <= horizon]
        items = active + upcoming
        if not items:
            return None
        k = self.next_turn()
        trip = items[k % len(items)]
        variant = k // len(items)                 # cycles each trip through its screens
        start, end = trip_span(trip)
        name = str(trip.get("name", "TRIP")).upper()
        label = name if len(active) > 1 else None

        if today < start:
            if variant % 2 == 0 or not trip["legs"]:
                return countdown_grid(name, (start - today).days, "blue")
            return self._route(trip)

        flight = next((f for f in trip.get("flights", []) if _d(f["date"]) == today), None)
        cur = current_leg(trip, today)
        screens = (["flight"] if flight else []) + (["here", "here", "next"] if cur else ["status"])
        screen = screens[variant % len(screens)]
        if screen == "flight":
            return self._flight(flight, label)
        if screen == "status":
            if trip["legs"]:
                return self._route(trip)
            return render_lines([f"{{blue}} {name}", "", f"DAY {(today - start).days + 1} OF {(end - start).days + 1}"]).grid
        idx, leg = cur
        if screen == "next":
            return self._next(trip, idx, today, end, label)
        return await self._here(leg, today, start, end, label)

    def _route(self, trip: dict):
        lines = [f"{{blue}} {str(trip.get('name', 'TRIP')).upper()}"]
        for leg in trip.get("legs", [])[:5]:
            lines.append(lr(month_day(_d(leg["arrive"])), leg["city"].upper()[:14]))
        return render_lines(lines, align="left").grid

    async def _here(self, leg: dict, today: dt.date, start: dt.date, end: dt.date, label: str | None = None):
        place = await self._place(leg)
        home = self.now()
        there = home.astimezone(ZoneInfo(place["tz"]))
        city = leg["city"].upper()
        return render_lines([
            f"{{blue}} {label}" if label else f"{{blue}} WE'RE IN {city}",
            lr(city[:12], fmt_time(there)),
            lr(self.get("trip_home_label").upper(), fmt_time(home)),
            "",
            await self._weather(place),
            f"DAY {(today - start).days + 1} OF {(end - start).days + 1}",
        ], align="left").grid

    def _next(self, trip: dict, idx: int, today: dt.date, end: dt.date, label: str | None = None):
        legs = trip.get("legs", [])
        lines = [f"{{blue}} {label}: NEXT" if label else "{blue} WHAT'S NEXT"]
        if idx + 1 < len(legs):
            nxt = legs[idx + 1]
            days = (_d(nxt["arrive"]) - today).days
            when = "TODAY" if days <= 0 else "TOMORROW" if days == 1 else f"IN {days} DAYS"
            lines += [nxt["city"].upper(), when]
        days_home = (end - today).days
        lines += ["", "HOME TODAY" if days_home <= 0 else "HOME TOMORROW" if days_home == 1 else f"HOME IN {days_home} DAYS"]
        return render_lines(lines).grid

    def _flight(self, f: dict, label: str | None = None):
        route = f"{f['from']} TO {f['to']}" if f.get("from") else (f"TO {f['to']}" if f.get("to") else "")
        lines = [f"{{blue}} {label}" if label else "{blue} FLYING TODAY",
                 "FLYING TODAY" if label else "", f.get("number", "").upper(), route]
        lines = [x for x in lines if x or not label]
        if f.get("depart"):
            lines.append(f"DEPARTS {f['depart']}")
        return render_lines(lines).grid
