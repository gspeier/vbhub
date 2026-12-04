"""What's coming up in the sky: meteor showers, full moons, solstices and equinoxes, eclipses,
planets at their best, and asteroids passing close to Earth.

Screens take turns: the list of the next few events, then one event in detail.

  {violet} COMING UP IN THE SKY
  DEC 13 GEMINIDS
  DEC 21 WINTER SOLSTICE
  DEC 23 FULL COLD MOON
  JAN 3  QUADRANTIDS
  JAN 9  ASTEROID 0.6 LD

Where each comes from:
  - full moons, solstices, equinoxes: calculated (Meeus), so they never run out
  - meteor showers: their usual yearly peak nights, with how bright the moon will be that night
  - eclipses and planet oppositions: a dated list below (NASA eclipse tables; planets from the
    annual sky calendars), through 2027; add more years to EVENTS as they come
  - asteroids: NASA JPL's close-approach data (free, no key): anything passing within 1 lunar
    distance (LD, the Moon's distance), or 100 m and bigger within 5 LD

On the evening of a good meteor shower, a visible eclipse, or an asteroid passing inside the
Moon's distance, the board says so once at 7 PM (VBHUB_SKYWATCH_ALERT_HOUR; VBHUB_SKYWATCH_ALERTS=false
turns this off).
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re

from ..fmt import MONTHS, clock_long as clock
from ..options import Opt
from ..render import render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin
from .sky import moon, moon_name, phase_times

log = logging.getLogger("vbhub.skywatch")

CAD_URL = "https://ssd-api.jpl.nasa.gov/cad.api"
AU_PER_LD = 0.00256955529      # the Moon's mean distance, in astronomical units
KM_PER_AU = 149_597_870.7

# (name, month, night-of day, best hourly rate under dark skies, tip)
SHOWERS = [
    ("QUADRANTIDS", 1, 3, 110, "BEST BEFORE DAWN"),
    ("LYRIDS", 4, 22, 18, "BEST BEFORE DAWN"),
    ("ETA AQUARIIDS", 5, 5, 30, "BEST BEFORE DAWN"),
    ("PERSEIDS", 8, 12, 100, "BEST AFTER MIDNIGHT"),
    ("ORIONIDS", 10, 21, 20, "BEST AFTER MIDNIGHT"),
    ("LEONIDS", 11, 17, 15, "BEST BEFORE DAWN"),
    ("GEMINIDS", 12, 13, 150, "GOOD ALL NIGHT"),
    ("URSIDS", 12, 22, 10, "BEST BEFORE DAWN"),
]

# Dated events (local calendar day, US Central). "alert": the evening the board mentions it.
EVENTS = [
    {"day": "2027-02-06", "name": "ANNULAR ECLIPSE", "lines": ["RING OF FIRE ECLIPSE", "OF THE SUN, SEEN FROM", "SOUTH AMERICA"]},
    {"day": "2027-02-10", "name": "JUPITER AT BEST", "lines": ["CLOSEST AND BRIGHTEST", "OF THE YEAR, UP ALL", "NIGHT IN LEO"]},
    {"day": "2027-02-19", "name": "MARS AT BEST", "lines": ["CLOSEST AND BRIGHTEST,", "UP ALL NIGHT, RED,", "NEAR JUPITER IN LEO"]},
    {"day": "2027-02-20", "name": "LUNAR ECLIPSE", "lines": ["A FAINT ECLIPSE OF THE", "MOON, SEEN FROM EUROPE", "AND AFRICA, NOT HERE"]},
    {"day": "2027-08-02", "name": "TOTAL ECLIPSE", "lines": ["TOTAL SOLAR ECLIPSE", "ACROSS SPAIN, NORTH", "AFRICA AND EGYPT"]},
    {"day": "2027-08-17", "name": "LUNAR ECLIPSE", "alert": "2027-08-16",
     "lines": ["A FAINT ECLIPSE OF THE", "MOON, VISIBLE HERE", "ABOUT 2 AM. IT DIMS", "ONLY SLIGHTLY"]},
    {"day": "2027-10-18", "name": "SATURN AT BEST", "lines": ["CLOSEST AND BRIGHTEST,", "UP ALL NIGHT. RINGS IN", "ANY SMALL TELESCOPE"]},
]

# Meeus, Astronomical Algorithms ch. 27: mean equinox/solstice (years 2000-3000) + periodic terms
_SEASON_MEAN = {
    3: (2451623.80984, 365242.37404, 0.05169, -0.00411, -0.00057),
    6: (2451716.56767, 365241.62603, 0.00325, 0.00888, -0.00030),
    9: (2451810.21715, 365242.01767, -0.11575, 0.00337, 0.00078),
    12: (2451900.05952, 365242.74049, -0.06223, -0.00823, 0.00032),
}
_SEASON_TERMS = [
    (485, 324.96, 1934.136), (203, 337.23, 32964.467), (199, 342.08, 20.186), (182, 27.85, 445267.112),
    (156, 73.14, 45036.886), (136, 171.52, 22518.443), (77, 222.54, 65928.934), (74, 296.72, 3034.906),
    (70, 243.58, 9037.513), (58, 119.81, 33718.147), (52, 297.17, 150.678), (50, 21.02, 2281.226),
    (45, 247.54, 29929.562), (44, 325.15, 31555.956), (29, 60.93, 4443.417), (18, 155.12, 67555.328),
    (17, 288.79, 4562.452), (16, 198.04, 62894.029), (14, 199.76, 31436.921), (12, 95.39, 14577.848),
    (12, 287.11, 31931.756), (12, 320.81, 34777.259), (9, 227.73, 1222.114), (8, 15.45, 16859.074),
]
SEASON_NAMES = {3: "SPRING EQUINOX", 6: "SUMMER SOLSTICE", 9: "FALL EQUINOX", 12: "WINTER SOLSTICE"}
SEASON_LINES = {
    3: ["DAY AND NIGHT ABOUT", "EQUAL. SPRING BEGINS"],
    6: ["THE LONGEST DAY", "OF THE YEAR"],
    9: ["DAY AND NIGHT ABOUT", "EQUAL. FALL BEGINS"],
    12: ["THE SHORTEST DAY. DAYS", "GET LONGER FROM HERE"],
}


def season_start(year: int, month: int) -> dt.datetime:
    """Moment of the equinox or solstice in `month` (3, 6, 9, 12) of `year`, in UTC."""
    y = (year - 2000) / 1000
    a, b, c, d, e = _SEASON_MEAN[month]
    jde0 = a + b * y + c * y ** 2 + d * y ** 3 + e * y ** 4
    t = (jde0 - 2451545.0) / 36525
    w = math.radians(35999.373 * t - 2.47)
    dl = 1 + 0.0334 * math.cos(w) + 0.0007 * math.cos(2 * w)
    s = sum(a_ * math.cos(math.radians(b_ + c_ * t)) for a_, b_, c_ in _SEASON_TERMS)
    jde = jde0 + 0.00001 * s / dl
    return dt.datetime(2000, 1, 1, 12, tzinfo=dt.timezone.utc) + dt.timedelta(days=jde - 2451545.0)


def short_day(d: dt.date) -> str:
    return f"{MONTHS[d.month - 1]} {d.day}"


def moon_quality(lit: float) -> str:
    return "DARK SKY: GOOD VIEWING" if lit < 0.3 else "SOME MOONLIGHT" if lit < 0.7 else "BRIGHT MOON: FEWER"


def size_m(h: float, diameter_km=None) -> int:
    """Diameter in meters: measured if JPL has it, else estimated from brightness (albedo 0.14)."""
    if diameter_km:
        return round(float(diameter_km) * 1000)
    return round(1329 / math.sqrt(0.14) * 10 ** (-h / 5) * 1000)


def nice_size(m: int) -> str:
    if m >= 1000:
        return f"{m / 1000:.1f} KM ACROSS".replace(".0 ", " ")
    step = 5 if m < 100 else 10
    return f"ABOUT {max(step, round(m / step) * step)} M ACROSS"


def asteroid_name(fullname: str, des: str) -> str:
    full = (fullname or "").strip()
    m = re.match(r"^\d*\s*([A-Za-z][A-Za-z' -]+?)\s*\(", full)       # "99942 Apophis (2004 MN4)"
    if m:
        return m.group(1).upper()
    m = re.search(r"\(([^)]+)\)", full)                               # "(2026 XA1)"
    return (m.group(1) if m else des).upper()


def parse_cad(data: dict, zone) -> list[dict]:
    fields = data.get("fields") or []
    out = []
    for row in data.get("data") or []:
        r = dict(zip(fields, row))
        try:
            when = dt.datetime.strptime(r["cd"], "%Y-%b-%d %H:%M").replace(tzinfo=dt.timezone.utc)
            dist_au = float(r["dist"])
            h = float(r.get("h") or 99)
        except (KeyError, TypeError, ValueError):
            continue
        ld = dist_au / AU_PER_LD
        size = size_m(h, r.get("diameter"))
        if not (ld <= 1 or (size >= 100 and ld <= 5)):
            continue
        local = when.astimezone(zone)
        out.append({"day": local.date(), "when": local, "ld": ld, "km": dist_au * KM_PER_AU,
                    "size": size, "speed": float(r.get("v_rel") or 0),
                    "who": asteroid_name(r.get("fullname", ""), r.get("des", ""))})
    return out


def asteroid_event(a: dict) -> dict:
    hour = clock(a["when"])
    miles = round(a["km"] * 0.621371 / 1000) * 1000
    ld = f"{a['ld']:.1f}"
    lines = [f"PASSES {short_day(a['day'])}, {hour}", f"{ld}X MOON'S DISTANCE", f"{miles:,} MILES AWAY",
             nice_size(a["size"])]
    if a["speed"]:
        lines.append(f"{round(a['speed'] * 2236.94 / 1000) * 1000:,} MPH")
    return {"day": a["day"], "name": f"ASTEROID {ld} LD", "title": f"ASTEROID {a['who']}"[:22],
            "lines": lines, "alert": a["day"] if a["ld"] <= 1 else None, "kind": "asteroid"}


def calendar_events(start: dt.date, end: dt.date, zone) -> list[dict]:
    out = []
    for year in {start.year, end.year}:
        for month in (3, 6, 9, 12):
            local = season_start(year, month).astimezone(zone)
            if start <= local.date() <= end:
                out.append({"day": local.date(), "name": SEASON_NAMES[month],
                            "lines": [f"{short_day(local.date())} AT {clock(local)}"] + SEASON_LINES[month]})
        for name, mo, d, zhr, tip in SHOWERS:
            day = dt.date(year, mo, d)
            if not start <= day <= end:
                continue
            midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), zone)
            lit = moon(midnight.astimezone(dt.timezone.utc))["lit"]
            good = zhr >= 50 and lit < 0.7
            out.append({"day": day, "name": name, "title": f"{name} METEORS"[:22],
                        "lines": [f"PEAK NIGHT {short_day(day)}", f"UP TO {zhr} AN HOUR", tip,
                                  f"MOON {round(lit * 100)}% LIT", moon_quality(lit)],
                        "alert": day if good else None})
    probe = dt.datetime.combine(start, dt.time(12), zone).astimezone(dt.timezone.utc)
    fulls = sorted({t for k in (0, 40, 80) for t in phase_times(probe + dt.timedelta(days=k), full=True)})
    for t in fulls:
        day = t.astimezone(zone).date()
        if start <= day <= end:
            name = moon_name(t, zone)
            out.append({"day": day, "name": f"FULL {name} MOON"[:15], "title": f"FULL {name} MOON",
                        "lines": [f"{short_day(day)} AT {clock(t.astimezone(zone))}", "RISES AROUND SUNSET"]})
    for e in EVENTS:
        day = dt.date.fromisoformat(e["day"])
        if start <= day <= end:
            alert = dt.date.fromisoformat(e["alert"]) if e.get("alert") else None
            out.append({**e, "day": day, "alert": alert})
    return out


def list_grid(events: list[dict]):
    lines = ["{violet} COMING UP IN THE SKY"]
    for e in events[:5]:
        lines.append((f"{short_day(e['day']):<7}{e['name']}"[:22], "left"))
    return render_lines(lines, valign="top").grid


def detail_grid(e: dict):
    title = e.get("title") or e["name"]
    return render_lines(["{violet} " + title[:20]] + e["lines"][:5]).grid


class SkywatchPlugin(Plugin):
    name = "skywatch"
    title = "Coming up in the sky"
    about = "Coming up in the sky: meteor showers, full moons, eclipses, planets, close asteroids (NASA JPL, no key)"
    options = [
        Opt("skywatch_days", 45, "How far ahead to look, in days", low=1),
        Opt("skywatch_alerts", True, "Say so on the evening of a good shower, a visible eclipse or a close asteroid"),
        Opt("skywatch_alert_hour", 19, "When that evening alert goes up (24-hour clock)", low=0, high=22),
    ]
    default_interval = 600

    async def asteroids(self, start: dt.date, end: dt.date) -> list[dict]:
        params = {"date-min": start.isoformat(), "date-max": end.isoformat(), "dist-max": "5LD",
                  "sort": "date", "diameter": "true", "fullname": "true"}
        try:
            data = await self.fetch_json(CAD_URL, params, ttl=6 * 3600)
        except Exception as e:  # noqa: BLE001  NASA being down shouldn't hide the rest of the sky
            log.info("skywatch: no asteroid data (%s)", e)
            return []
        return [asteroid_event(a) for a in parse_cad(data, self.settings.zone)]

    async def events(self, today: dt.date) -> list[dict]:
        end = today + dt.timedelta(days=self.get("skywatch_days"))
        out = calendar_events(today, end, self.settings.zone) + await self.asteroids(today, end)
        return sorted(out, key=lambda e: (e["day"], e["name"]))

    async def build(self):
        events = await self.events(self.today())
        if not events:
            return None
        k = self.next_turn()
        if k % 2 == 0:
            return list_grid(events)
        return detail_grid(events[(k // 2) % min(len(events), 5)])

    async def watch(self):
        if not self.get("skywatch_alerts"):
            return None
        now = self.now()
        at = self.get("skywatch_alert_hour")
        if not (at <= now.hour < at + 2):
            return None
        for e in await self.events(now.date() - dt.timedelta(days=1)):
            if e.get("alert") != now.date():
                continue
            key = f"alerted:{e['name']}:{e['day'].isoformat()}"
            if self.kv(key):
                continue
            self.kv_set(key, True)
            title = (e.get("title") or e["name"])[:22]
            grid = render_lines(["{violet}{violet} TONIGHT {violet}{violet}", title] + e["lines"][:4]).grid
            return Message(grid=grid, priority=PRIORITIES["normal"], hold_seconds=300, ttl_seconds=3 * 3600,
                           key=f"skywatch:{key}")
        return None
