"""Metro-North at one station, for old times' sake: what's leaving right now, in New York time.

  {blue} CRESTWOOD NY 12:26P
  TO GRAND CENTRAL
  12:47 PM  ARR 1:21 PM
  NORTH TO SOUTHEAST
  1:03 PM
  {blue}{blue} HARLEM LINE {blue}{blue}

From the MTA's published schedule (GTFS, free, no key), downloaded weekly to the hub's data folder
and boiled down to the one station. No live delays: this is the timetable.

  VBHUB_TRAIN_STATION=Crestwood        a stop name in the feed
  VBHUB_TRAIN_LINE=HARLEM LINE         the label on the bottom row
  VBHUB_TRAIN_GTFS_URL=https://rrgtfsfeeds.s3.amazonaws.com/gtfsmnr.zip
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import json
import logging
import time
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

from ..render import render_lines
from .base import Plugin

log = logging.getLogger("vbhub.metronorth")

GTFS_URL = "https://rrgtfsfeeds.s3.amazonaws.com/gtfsmnr.zip"
NY = ZoneInfo("America/New_York")
TERMINAL = "grand central"
REFRESH = 7 * 86400


def _secs(hms: str) -> int | None:
    """GTFS times can run past 24:00 for trains after midnight on the same service day."""
    try:
        h, m, s = (int(x) for x in hms.strip().split(":"))
    except ValueError:
        return None
    return h * 3600 + m * 60 + s


def _rows(z: zipfile.ZipFile, name: str):
    if name not in z.namelist():
        return
    with z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))


def build_index(zip_bytes: bytes, station: str) -> dict:
    """The whole feed -> just what the board needs for one station:
    {"station", "services": {service_id: {"days": [...], "start", "end"}}, "added": {date: [sid]},
     "removed": {date: [sid]}, "trains": [[service_id, secs_at_station, "south"/"north", gct_secs, dest]]}"""
    z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    want = station.strip().lower()
    stops = {r["stop_id"]: r["stop_name"] for r in _rows(z, "stops.txt")}
    here = {sid for sid, n in stops.items() if n.strip().lower() == want}
    if not here:
        raise ValueError(f"no stop named {station!r} in the Metro-North feed")
    gct = {sid for sid, n in stops.items() if n.strip().lower().startswith(TERMINAL)}
    trips = {r["trip_id"]: (r["service_id"], r.get("trip_headsign", "")) for r in _rows(z, "trips.txt")}

    seen: dict[str, dict] = {}                                   # trip -> {"here": (seq, secs), "gct": ...}
    last: dict[str, tuple[int, str]] = {}                        # trip -> (seq, stop_id) of its final stop
    for r in _rows(z, "stop_times.txt"):
        trip, sid = r["trip_id"], r["stop_id"]
        try:
            seq = int(r["stop_sequence"])
        except (KeyError, ValueError):
            continue
        if trip not in last or seq > last[trip][0]:
            last[trip] = (seq, sid)
        if sid in here or sid in gct:
            t = _secs(r.get("departure_time") or r.get("arrival_time") or "")
            arr = _secs(r.get("arrival_time") or r.get("departure_time") or "")
            seen.setdefault(trip, {})["here" if sid in here else "gct"] = (seq, t if sid in here else arr)

    trains = []
    for trip, at in seen.items():
        if "here" not in at or trip not in trips or at["here"][1] is None:
            continue
        service, headsign = trips[trip]
        seq, secs = at["here"]
        if last.get(trip, (0, ""))[1] in here:
            continue                                             # ends here: nothing leaves
        g = at.get("gct")
        if g and g[0] > seq:
            trains.append([service, secs, "south", g[1], "GRAND CENTRAL"])
        elif not g or g[0] < seq:
            dest = headsign or stops.get(last.get(trip, (0, ""))[1], "")
            trains.append([service, secs, "north", None, dest.upper()])
    trains.sort(key=lambda t: t[1])

    services = {}
    for r in _rows(z, "calendar.txt"):
        days = [r[d] == "1" for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")]
        services[r["service_id"]] = {"days": days, "start": r["start_date"], "end": r["end_date"]}
    added: dict[str, list] = {}
    removed: dict[str, list] = {}
    for r in _rows(z, "calendar_dates.txt"):
        (added if r["exception_type"] == "1" else removed).setdefault(r["date"], []).append(r["service_id"])
    return {"station": stops[min(here)], "services": services, "added": added, "removed": removed,
            "trains": trains}


def running(index: dict, day: dt.date) -> set[str]:
    key = day.strftime("%Y%m%d")
    out = {sid for sid, s in index["services"].items()
           if s["start"] <= key <= s["end"] and s["days"][day.weekday()]}
    out |= set(index["added"].get(key, []))
    return out - set(index["removed"].get(key, []))


def next_trains(index: dict, now: dt.datetime) -> dict:
    """Next departure each way after `now` (New York time), looking into tomorrow if needed.
    {"south": (leaves, arrives_gct), "north": (leaves, dest)}"""
    now = now.astimezone(NY)
    found: dict = {}
    for offset in (-1, 0, 1):                                    # yesterday's after-midnight trains too
        day = now.date() + dt.timedelta(days=offset)
        base = dt.datetime.combine(day, dt.time(0), NY)
        live = running(index, day)
        for service, secs, way, gct, dest in index["trains"]:
            if way in found and found[way][0] <= base + dt.timedelta(seconds=secs):
                continue
            if service not in live:
                continue
            leaves = base + dt.timedelta(seconds=secs)
            if leaves < now:
                continue
            other = base + dt.timedelta(seconds=gct) if gct is not None else dest
            if way not in found or leaves < found[way][0]:
                found[way] = (leaves, other)
    return found


def clock(t: dt.datetime) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def station_grid(station: str, line: str, now: dt.datetime, found: dict):
    now = now.astimezone(NY)
    short = clock(now).replace(" AM", "A").replace(" PM", "P")
    lines = ["{blue} " + f"{station.upper()} NY {short}"[-20:]]
    if "south" in found:
        leaves, arrives = found["south"]
        lines += ["TO GRAND CENTRAL", f"{clock(leaves)}  ARR {clock(arrives)}"]
    if "north" in found:
        leaves, dest = found["north"]
        lines += [f"NORTH TO {dest}"[:22], clock(leaves)]
    if not found:
        lines += ["", "NO MORE TRAINS TODAY"]
    lines.append("{blue}{blue} " + line.upper()[:16] + " {blue}{blue}")
    return render_lines(lines).grid


class MetroNorthPlugin(Plugin):
    name = "metronorth"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.station = str(self.settings.opt("train_station", "Crestwood"))
        self.line = str(self.settings.opt("train_line", "HARLEM LINE"))
        self.url = str(self.settings.opt("train_gtfs_url", GTFS_URL))
        self.folder = Path(self.settings.db_path).resolve().parent
        self._index: dict | None = None
        self._retry_at = 0.0

    @property
    def _cache(self) -> Path:
        return self.folder / f"metronorth-{self.station.lower().replace(' ', '-')}.json"

    def _now(self) -> dt.datetime:
        return dt.datetime.now(NY)

    async def index(self) -> dict:
        path = self._cache
        fresh = path.exists() and time.time() - path.stat().st_mtime < REFRESH
        if self._index and fresh:
            return self._index
        if fresh or (path.exists() and time.time() < self._retry_at):
            self._index = self._index or json.loads(path.read_text())
            return self._index
        try:
            r = await self.http.get(self.url, timeout=120, follow_redirects=True)
            r.raise_for_status()
            idx = await asyncio.to_thread(build_index, r.content, self.station)
            path.write_text(json.dumps(idx))
            self._index = idx
        except Exception as e:                                   # an old timetable beats no timetable
            if not path.exists():
                raise
            log.warning("metronorth: couldn't refresh the schedule (%s); using the last copy", e)
            self._retry_at = time.time() + 3600
            self._index = json.loads(path.read_text())
        return self._index

    async def build(self):
        idx = await self.index()
        now = self._now()
        return station_grid(idx["station"], self.line, now, next_trains(idx, now))
