"""Sunrise and sunset, worked out on the Pi (no network), good to about a minute.

The standard sunrise equation (en.wikipedia.org/wiki/Sunrise_equation). Rotation blocks use it, so a
block can start at "sunset" without waiting on a weather service.
"""
from __future__ import annotations

import datetime as dt
import math
import re

_J2000 = 2451545.0


def _jd_to_utc(jd: float) -> dt.datetime:
    return dt.datetime(2000, 1, 1, 12, tzinfo=dt.timezone.utc) + dt.timedelta(days=jd - _J2000)


def sun_times(day: dt.date, lat: float, lon: float) -> tuple[dt.datetime, dt.datetime] | None:
    """(sunrise, sunset) in UTC for this date at this place; None when the sun doesn't rise or set."""
    jd_noon = day.toordinal() + 1721425.0                    # Julian day at 12:00 UTC on that date
    n = round(jd_noon - _J2000 + 0.0008 - lon / 360)         # the solar day nearest local noon
    mean_noon = n - lon / 360
    m = math.radians((357.5291 + 0.98560028 * mean_noon) % 360)
    c = 1.9148 * math.sin(m) + 0.0200 * math.sin(2 * m) + 0.0003 * math.sin(3 * m)
    ecl = math.radians((math.degrees(m) + c + 180 + 102.9372) % 360)
    transit = _J2000 + mean_noon + 0.0053 * math.sin(m) - 0.0069 * math.sin(2 * ecl)
    dec = math.asin(math.sin(ecl) * math.sin(math.radians(23.4397)))
    phi = math.radians(lat)
    cos_w = (math.sin(math.radians(-0.833)) - math.sin(phi) * math.sin(dec)) / (math.cos(phi) * math.cos(dec))
    if not -1 <= cos_w <= 1:
        return None
    half = math.degrees(math.acos(cos_w)) / 360
    return _jd_to_utc(transit - half), _jd_to_utc(transit + half)


_SPEC = re.compile(r"^(sunrise|sunset)\s*(?:([+-])\s*(\d+))?$")


def resolve(spec: str, day: dt.date, zone, lat: float | None, lon: float | None) -> dt.time | None:
    """A rotation time: "07:00", "sunrise", "sunset", or either with minutes added or taken
    away ("sunset-30", "sunrise+45"). None when the sun doesn't rise or set that day."""
    s = str(spec).strip().lower()
    hit = _SPEC.match(s)
    if not hit:
        return dt.time.fromisoformat(s)
    if lat is None or lon is None:
        raise ValueError(f"{spec!r} needs home's location (VBHUB_WEATHER_LAT and VBHUB_WEATHER_LON)")
    times = sun_times(day, lat, lon)
    if times is None:
        return None
    t = times[0] if hit[1] == "sunrise" else times[1]
    if hit[3]:
        t += dt.timedelta(minutes=int(hit[3]) * (1 if hit[2] == "+" else -1))
    return t.astimezone(zone).time().replace(second=0, microsecond=0)
