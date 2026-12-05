"""Tour dates for the artists you follow, anywhere in the world, from Ticketmaster's Discovery API.

  {orange} RADIOHEAD ON TOUR
  JUN  3 LONDON GB
  JUN  5 PARIS FR
  JUN  9 BERLIN DE
  + 14 MORE

One artist per screen; artists with nothing scheduled are skipped. When an artist announces new
dates it interrupts once ("TOUR NEWS ... 12 NEW DATES"). Ticketmaster covers North America, the
UK and Ireland, most of Europe, Australia and New Zealand; shows sold elsewhere won't appear.

Needs a free key: https://developer-acct.ticketmaster.com/user/register (the "Consumer Key").
"""
from __future__ import annotations

import datetime as dt
import logging

from ..fmt import MONTHS, month_day
from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import PRIORITIES, Message
from .base import Plugin

API = "https://app.ticketmaster.com/discovery/v2/"
log = logging.getLogger("vbhub.tours")


def parse_events(data: dict) -> list[dict]:
    out, seen = [], set()
    for e in (data.get("_embedded") or {}).get("events") or []:
        day = ((e.get("dates") or {}).get("start") or {}).get("localDate")
        venues = (e.get("_embedded") or {}).get("venues") or [{}]
        v = venues[0]
        city = str((v.get("city") or {}).get("name") or "").upper()
        country = str((v.get("country") or {}).get("countryCode") or "").upper()
        if not day or (day, city) in seen:
            continue
        seen.add((day, city))
        out.append({"id": str(e.get("id")), "date": day, "city": city, "country": country})
    return sorted(out, key=lambda x: x["date"])


def show_line(s: dict) -> str:
    d = dt.date.fromisoformat(s["date"])
    room = 22 - 7 - (len(s["country"]) + 1 if s["country"] else 0)
    return f"{MONTHS[d.month - 1]} {d.day:>2} {s['city'][:room]}" + (f" {s['country']}" if s["country"] else "")


def tour_grid(artist: str, shows: list[dict]):
    head = f"{artist.upper()} ON TOUR"
    lines = ["{orange} " + (head if len(head) <= 20 else artist.upper()[:20])]
    lines += [show_line(s) for s in shows[:4]]
    if len(shows) > 4:
        lines.append(f"+ {len(shows) - 4} MORE")
    return render_lines(lines, align="left").grid


def news_grid(artist: str, new: list[dict]):
    first = new[0]
    d = dt.date.fromisoformat(first["date"])
    lines = ["{orange}{orange} TOUR NEWS {orange}{orange}", artist.upper()[:22],
             f"{len(new)} NEW DATE{'S' if len(new) != 1 else ''}",
             lr("FIRST", month_day(d)), first["city"][:22]]
    return render_lines(lines).grid


class ToursPlugin(Plugin):
    name = "tours"
    title = "Tour dates"
    about = "Tour dates worldwide (free Ticketmaster \"Consumer Key\": developer-acct.ticketmaster.com)"
    options = [
        Opt("ticketmaster_key", None, "", kind="secret"),
        Opt("tour_artists", [], "Artists to follow on tour (default: VBHUB_MUSIC_ARTISTS)"),
    ]
    default_interval = 6 * 3600

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.artists = self.get("tour_artists") or self.get("music_artists")
        self.key = self.get("ticketmaster_key")

    async def _get(self, path: str, params: dict) -> dict:
        return await self.fetch_json(API + path, {**params, "apikey": self.key}, ttl=3 * 3600)

    async def attraction(self, name: str) -> str | None:
        ids = self.kv("ids", {})
        if name.lower() in ids:
            return ids[name.lower()]
        data = await self._get("attractions.json", {"keyword": name, "classificationName": "music", "size": 10})
        found = (data.get("_embedded") or {}).get("attractions") or []
        best = next((a for a in found if str(a.get("name", "")).lower() == name.lower()), None)
        if not best:
            return None
        ids[name.lower()] = best["id"]
        self.kv_set("ids", ids)
        return best["id"]

    async def shows(self, name: str) -> list[dict]:
        aid = await self.attraction(name)
        if not aid:
            return []
        data = await self._get("events.json", {"attractionId": aid, "sort": "date,asc", "size": 100})
        return parse_events(data)

    async def build(self):
        if not self.key:
            raise ValueError("set VBHUB_TICKETMASTER_KEY (free from developer.ticketmaster.com)")
        if not self.artists:
            raise ValueError("set VBHUB_TOUR_ARTISTS or VBHUB_MUSIC_ARTISTS")
        for _ in range(len(self.artists)):
            name = self.artists[self.next_turn() % len(self.artists)]
            try:
                shows = await self.shows(name)
            except Exception as e:  # noqa: BLE001
                log.warning("tours: %s failed: %s", name, e)
                continue
            if shows:
                return tour_grid(name, shows)
        return None

    async def watch(self):
        if not self.key or not self.artists:
            return None
        known = self.kv("known", {})
        for name in self.artists:
            try:
                shows = await self.shows(name)
            except Exception as e:  # noqa: BLE001
                log.warning("tours: %s failed: %s", name, e)
                continue
            ids = [s["id"] for s in shows]
            if name.lower() not in known:                       # first look: remember, don't announce
                known[name.lower()] = ids
                self.kv_set("known", known)
                continue
            new = [s for s in shows if s["id"] not in known[name.lower()]]
            known[name.lower()] = (known[name.lower()] + [s["id"] for s in new])[-500:]
            self.kv_set("known", known)
            if new:
                await self.alert(f"{name}: {len(new)} new tour date{'s' if len(new) != 1 else ''}",
                                 ", ".join(s["city"].title() for s in new[:5]))
                return Message(grid=news_grid(name, new), priority=PRIORITIES["normal"], hold_seconds=300,
                               ttl_seconds=6 * 3600, key=f"tours:{name.lower()}", animation="slot_machine")
        return None
