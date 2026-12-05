"""Northern lights: will tonight be worth stepping outside, at home and up at the cabin?

Uses NOAA's free 3-day Kp forecast (the planetary geomagnetic index, 0-9). How strong it needs
to be depends on how far north you are: about Kp 6 for the Twin Cities, Kp 5 for Duluth. That's
worked out from each place's latitude; override it with VBHUB_AURORA_KP (e.g. Duluth:4).
Cloud cover tonight comes from Open-Meteo, since a strong storm behind thick clouds shows nothing.

  - In the rotation: an AURORA TONIGHT screen on nights when any place is in range (Kp forecast
    for tonight at or near that place's threshold). Skipped otherwise.
  - Live: when the measured Kp reaches a place's threshold after dark, a phone alert (if phone
    alerts are set up) and a board alert, once a night per place. During quiet hours the board
    alert only shows if plugin:aurora is in VBHUB_QUIET_ALLOW.

Places: home and VBHUB_WEATHER_PLACES (not trip destinations).
"""
from __future__ import annotations

import datetime as dt
import logging

from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin
from .weather import URL as WEATHER_URL, all_places

log = logging.getLogger("vbhub.aurora")
KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"
NIGHT = (18, 6)          # local hours counted as "tonight": 6 PM to 6 AM


def kp_needed(lat: float) -> int:
    """Rough Kp at which the aurora is visible overhead-to-north at this latitude (North America)."""
    return max(1, min(9, round((66 - abs(lat)) / 3.5)))


def parse_kp(data) -> list[tuple[dt.datetime, float, str]]:
    """NOAA's product as [(start of 3-hour period UTC, kp, observed|estimated|predicted)].
    Handles both the list-of-lists (with a header row) and list-of-objects shapes."""
    out = []
    for row in data or []:
        if isinstance(row, dict):
            t, kp, kind = row.get("time_tag"), row.get("kp"), row.get("observed") or row.get("type") or ""
        else:
            if not row or row[0] == "time_tag":
                continue
            t, kp, kind = row[0], row[1], row[2] if len(row) > 2 else ""
        try:
            when = dt.datetime.fromisoformat(str(t).replace("Z", "")).replace(tzinfo=dt.timezone.utc)
            out.append((when, float(kp), str(kind or "").lower()))
        except (TypeError, ValueError):
            continue
    return out


def night_window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """Tonight in local time: 6 PM to 6 AM (after midnight, the night that's still going)."""
    start_day = now.date() if now.hour >= NIGHT[1] else now.date() - dt.timedelta(days=1)
    start = dt.datetime.combine(start_day, dt.time(NIGHT[0]), now.tzinfo)
    return start, start + dt.timedelta(hours=24 - NIGHT[0] + NIGHT[1])


def tonight_max(kp: list, now: dt.datetime) -> float:
    start, end = night_window(now)
    vals = [v for t, v, _ in kp if t < end and t + dt.timedelta(hours=3) > start]
    return max(vals, default=0.0)


def current_kp(kp: list, now: dt.datetime) -> float | None:
    past = [(t, v) for t, v, kind in kp if t <= now and kind in ("observed", "estimated")]
    return max(past)[1] if past else None


def chance(kp: float, need: int) -> str:
    if kp >= need + 1:
        return "LIKELY"
    if kp >= need - 0.34:                  # NOAA's "5-" (4.67) counts as reaching 5
        return "POSSIBLE"
    if kp >= need - 1.34:
        return "LOW, LOOK NORTH"
    return ""


def sky_word(cloud: float | None) -> str:
    if cloud is None:
        return ""
    return "CLEAR SKIES" if cloud < 30 else "SOME CLOUDS" if cloud < 70 else "CLOUDY"


def aurora_grid(kp: float, rows: list[tuple[str, str, str]]):
    lines = [lr("{green} AURORA TONIGHT", f"KP {kp:.0f}")]
    for name, odds, sky in rows[:2]:
        lines.append(lr(name[:22 - len(odds) - 1], odds))
        lines.append(f"  {sky}" if sky else "")
    lines.append("BEST 10P-2A LOOK NORTH")
    return render_lines(lines[:6], align="left", valign="top").grid


class AuroraPlugin(Plugin):
    name = "aurora"
    title = "Northern lights"
    about = "Northern lights (NOAA): home and VBHUB_WEATHER_PLACES"
    options = [Opt("aurora_kp", [], "The Kp each place needs is worked out from its latitude (about 6 for the "
                   "Twin Cities, 5 for Duluth); override per place, e.g. Duluth:4")]
    default_interval = 900

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.overrides = {}
        for item in self.get("aurora_kp"):
            if ":" in item:
                name, val = item.rsplit(":", 1)
                try:
                    self.overrides[name.strip().upper()] = int(float(val))
                except ValueError:
                    pass

    async def _places(self) -> list[dict]:
        places = await all_places(self.settings, self.peers, trips=False)
        return [{**p, "need": self.overrides.get(p["name"], kp_needed(p["lat"]))} for p in places]

    async def _kp(self) -> list:
        return parse_kp(await self.fetch_json(KP_URL, ttl=900))

    async def _cloud(self, place: dict, now: dt.datetime) -> float | None:
        """Average cloud cover from 9 PM to 2 AM tonight at this place."""
        try:
            data = await self.fetch_json(WEATHER_URL, {"latitude": place["lat"], "longitude": place["lon"],
                                                       "hourly": "cloud_cover", "timezone": "auto",
                                                       "forecast_days": 2}, ttl=1800)
            h = data.get("hourly") or {}
            start, _ = night_window(now.replace(tzinfo=None))
            want = {(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(3, 9)}
            vals = [c for t, c in zip(h.get("time", []), h.get("cloud_cover", [])) if t in want and c is not None]
            return sum(vals) / len(vals) if vals else None
        except Exception as e:  # noqa: BLE001  clouds are a nice-to-have
            log.info("aurora: no cloud cover for %s (%s)", place["name"], e)
            return None

    async def build(self):
        now = self.now()
        kp = tonight_max(await self._kp(), now)
        rows = []
        for p in await self._places():
            odds = chance(kp, p["need"])
            if odds:
                rows.append((p["name"], odds, sky_word(await self._cloud(p, now)), p["need"]))
        if not any(r[1] in ("LIKELY", "POSSIBLE") for r in rows):
            return None
        rows.sort(key=lambda r: r[3])                   # the most likely place first
        return aurora_grid(kp, [r[:3] for r in rows])

    async def watch(self):
        """Live: the measured Kp just reached a place's level, it's dark there, and not too cloudy."""
        now = self.now()
        if NIGHT[1] <= now.hour < NIGHT[0]:
            return None
        kp_now = current_kp(await self._kp(), now)
        if kp_now is None:
            return None
        night = night_window(now)[0].date().isoformat()
        done = self.kv("alerted", {})
        for p in sorted(await self._places(), key=lambda p: p["need"]):
            if kp_now < p["need"] - 0.34 or done.get(p["name"]) == night:
                continue
            cloud = await self._cloud(p, now)
            if cloud is not None and cloud >= 85:
                continue
            done[p["name"]] = night
            self.kv_set("alerted", done)
            await self.alert("Northern lights possible now", f"{p['name'].title()}: Kp {kp_now:.1f}. Look north.")
            grid = render_lines(["{green} NORTHERN LIGHTS {green}", "", "POSSIBLE RIGHT NOW",
                                 p["name"][:22], f"KP {kp_now:.1f} - LOOK NORTH", sky_word(cloud)]).grid
            return Message(grid=grid, priority=PRIORITIES["high"], hold_seconds=1200, ttl_seconds=7200,
                           key="aurora:now", source="plugin:aurora")
        return None
