"""Sun and moon: sunrise, sunset, how much daylight (and how it's changing), and the moon phase.

Sunrise and sunset come from Open-Meteo for home (no key). Moon phases are worked out on the Pi
with Meeus's lunar-phase algorithm, accurate to a few minutes, so "full moon tonight" is right.

  - Every day, a SUN & MOON screen in the rotation.
  - On full-moon nights (the full moon falls between noon today and noon tomorrow), a full-moon
    screen instead, with the moon's traditional name (Wolf, Snow, Worm, Pink, Flower, Strawberry,
    Buck, Sturgeon, Harvest, Hunter's, Beaver, Cold; a second full moon in a month is a Blue Moon).
  - The morning summary gets a sunrise/sunset line when there's room, and "FULL MOON TONIGHT".
"""
from __future__ import annotations

import datetime as dt
import logging
import math

from .. import charset
from ..render import lr, render_lines
from .base import Plugin
from .weather import URL as WEATHER_URL, home_place

log = logging.getLogger("vbhub.sky")
SYNODIC = 29.530588861
NAMES = ["WOLF", "SNOW", "WORM", "PINK", "FLOWER", "STRAWBERRY", "BUCK", "STURGEON", "HARVEST",
         "HUNTER'S", "BEAVER", "COLD"]


def _phase_jde(k: float, full: bool) -> float:
    """Julian Ephemeris Day of the new (k whole) or full (k + 0.5) moon. Meeus, ch. 49."""
    T = k / 1236.85
    jde = (2451550.09766 + SYNODIC * k + 0.00015437 * T**2 - 0.000000150 * T**3 + 0.00000000073 * T**4)
    E = 1 - 0.002516 * T - 0.0000074 * T**2
    r = math.radians
    M = r(2.5534 + 29.10535670 * k - 0.0000014 * T**2 - 0.00000011 * T**3)
    Mp = r(201.5643 + 385.81693528 * k + 0.0107582 * T**2 + 0.00001238 * T**3 - 0.000000058 * T**4)
    F = r(160.7108 + 390.67050284 * k - 0.0016118 * T**2 - 0.00000227 * T**3 + 0.000000011 * T**4)
    Om = r(124.7746 - 1.56375588 * k + 0.0020672 * T**2 + 0.00000215 * T**3)
    s = math.sin
    a, b = (-0.40614, 0.17302) if full else (-0.40720, 0.17241)
    c, d = (0.01614, 0.01043) if full else (0.01608, 0.01039)
    e, f = (0.00734, -0.00515) if full else (0.00739, -0.00514)
    g = 0.00209 if full else 0.00208
    jde += (a * s(Mp) + b * E * s(M) + c * s(2 * Mp) + d * s(2 * F) + e * E * s(Mp - M) + f * E * s(Mp + M)
            + g * E * E * s(2 * M) - 0.00111 * s(Mp - 2 * F) - 0.00057 * s(Mp + 2 * F)
            + 0.00056 * E * s(2 * Mp + M) - 0.00042 * s(3 * Mp) + 0.00042 * E * s(M + 2 * F)
            + 0.00038 * E * s(M - 2 * F) - 0.00024 * E * s(2 * Mp - M) - 0.00017 * s(Om))
    return jde


def _jd_to_utc(jd: float) -> dt.datetime:
    return dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(days=jd - 2440587.5)


def _k_near(when: dt.datetime) -> int:
    return math.floor((when.year + (when.timetuple().tm_yday - 1) / 365.25 - 2000) * 12.3685)


def phase_times(when: dt.datetime, full: bool) -> list[dt.datetime]:
    """New or full moons (UTC) from about two months before `when` to two after."""
    k0 = _k_near(when)
    return [_jd_to_utc(_phase_jde(k + (0.5 if full else 0), full)) for k in range(k0 - 2, k0 + 3)]


def moon(when: dt.datetime) -> dict:
    """{'phase': 'WAXING GIBBOUS', 'lit': 0..1, 'age': days since new, 'next_full': datetime}."""
    news = phase_times(when, full=False)
    prev_new = max(t for t in news if t <= when)
    next_new = min(t for t in news if t > when)
    frac = (when - prev_new) / (next_new - prev_new)
    lit = (1 - math.cos(2 * math.pi * frac)) / 2
    names = [(0.0339, "NEW MOON"), (0.2161, "WAXING CRESCENT"), (0.2839, "FIRST QUARTER"),
             (0.4661, "WAXING GIBBOUS"), (0.5339, "FULL MOON"), (0.7161, "WANING GIBBOUS"),
             (0.7839, "LAST QUARTER"), (0.9661, "WANING CRESCENT"), (1.01, "NEW MOON")]
    phase = next(n for limit, n in names if frac < limit)
    fulls = phase_times(when, full=True)
    return {"phase": phase, "lit": lit, "age": (when - prev_new).total_seconds() / 86400,
            "next_full": min(t for t in fulls if t > when - dt.timedelta(days=1))}


def full_moon_tonight(now: dt.datetime) -> dt.datetime | None:
    """The full moon, if it falls between noon today and noon tomorrow (local)."""
    noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
    for t in phase_times(now.astimezone(dt.timezone.utc), full=True):
        if noon <= t.astimezone(now.tzinfo) < noon + dt.timedelta(days=1):
            return t
    return None


def moon_name(full: dt.datetime, zone) -> str:
    local = full.astimezone(zone)
    month_fulls = [t for t in phase_times(full, full=True) if t.astimezone(zone).month == local.month
                   and t.astimezone(zone).year == local.year]
    if len(month_fulls) > 1 and full == max(month_fulls):
        return "BLUE"
    return NAMES[local.month - 1]


def fmt(t: dt.datetime) -> str:
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d}{'A' if t.hour < 12 else 'P'}"


def span(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m // 60}H {m % 60}M"


def change(seconds: float) -> str:
    sign = "+" if seconds >= 0 else "-"
    s = round(abs(seconds))
    return f"{sign}{s // 60}M {s % 60}S" if s >= 60 else f"{sign}{s}S"


def sky_grid(day: dict, mo: dict, label: str):
    return render_lines([
        lr("{yellow} SUN & MOON", label),
        lr("SUNRISE", fmt(day["rise"])),
        lr("SUNSET", fmt(day["set"])),
        lr("DAYLIGHT", span(day["length"])),
        lr("VS YESTERDAY", change(day["delta"])),
        lr("MOON", mo["phase"]),
    ], align="left").grid


DISC = ["  XXX  ", " XXXXX ", "XXXXXXX", "XXXXXXX", " XXXXX ", "  XXX  "]


def full_moon_grid(name: str, rise_hint: str = ""):
    """A moon disc on the left, the words on the right."""
    tile = charset.tile("yellow")
    text = render_lines(["", "FULL MOON", "TONIGHT", "", f"THE {name}" if len(name) <= 10 else name, "MOON"],
                        cols=14, align="left").grid
    grid = []
    for r in range(6):
        disc = [tile if ch == "X" else 0 for ch in DISC[r]]
        grid.append(disc + [0] + text[r])
    return grid


class SkyPlugin(Plugin):
    name = "sky"

    def _now(self) -> dt.datetime:
        return dt.datetime.now(self.settings.zone)

    async def sun(self, today: dt.date) -> dict:
        """{'rise', 'set', 'length' (s), 'delta' (s vs yesterday)} for home."""
        place = home_place(self.settings)
        if not place:
            raise ValueError("set VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON")
        data = await self.fetch_json(WEATHER_URL, {"latitude": place["lat"], "longitude": place["lon"],
                                                   "daily": "sunrise,sunset,daylight_duration",
                                                   "timezone": self.settings.opt("tz", "America/Chicago"),
                                                   "past_days": 1, "forecast_days": 2}, ttl=6 * 3600)
        d = data["daily"]
        i = d["time"].index(today.isoformat())
        z = self.settings.zone
        return {"rise": dt.datetime.fromisoformat(d["sunrise"][i]).replace(tzinfo=z),
                "set": dt.datetime.fromisoformat(d["sunset"][i]).replace(tzinfo=z),
                "length": float(d["daylight_duration"][i]),
                "delta": float(d["daylight_duration"][i]) - float(d["daylight_duration"][i - 1])}

    async def morning_lines(self, today: dt.date) -> list[str]:
        now = self._now()
        out = []
        if full_moon_tonight(now):
            out.append("{yellow} FULL MOON TONIGHT")
        try:
            s = await self.sun(today)
            out.append(lr("SUN " + fmt(s["rise"]), fmt(s["set"])))
        except Exception as e:  # noqa: BLE001  sunrise is a nice-to-have in the summary
            log.info("sky: no sunrise for the morning summary (%s)", e)
        return out

    async def build(self):
        now = self._now()
        full = full_moon_tonight(now)
        if full:
            return full_moon_grid(moon_name(full, self.settings.zone))
        day = await self.sun(now.date())
        return sky_grid(day, moon(now.astimezone(dt.timezone.utc)), f"{now:%b} {now.day}".upper())
