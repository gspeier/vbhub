"""Weather alerts from the National Weather Service (free, no key; US places only).

Checks every 5 minutes for home, VBHUB_WEATHER_PLACES (the cabin) and any US trip destination.

  - A *warning* at home (winter storm, blizzard, extreme cold, tornado...) interrupts the board
    once, with a red header. Tornado, blizzard and other life-safety warnings are urgent and get
    through quiet hours; the rest wait for morning if it's quiet.
  - Every active warning, watch or advisory, anywhere on the list, shows in the rotation until it
    ends. With nothing active, the screen is skipped.
"""
from __future__ import annotations

import datetime as dt
import logging

from ..options import Opt
from ..render import lr, render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .base import Plugin
from .weather import all_places

log = logging.getLogger("vbhub.nws")
URL = "https://api.weather.gov/alerts/active"
HEADERS = {"Accept": "application/geo+json"}     # the NWS also wants the hub's User-Agent (set for all)
DEFAULT_URGENT = ["Tornado Warning", "Blizzard Warning", "Extreme Wind Warning", "Ice Storm Warning",
                  "Flash Flood Warning", "Severe Thunderstorm Warning"]
SHORT = [("WINTER WEATHER", "WINTER WX"), ("THUNDERSTORM", "T-STORM"), ("ADVISORY", "ADVISORY"),
         ("SPECIAL WEATHER STATEMENT", "WEATHER STATEMENT")]


def in_us(p: dict) -> bool:
    """Roughly the US and its territories; NWS has nothing for anywhere else."""
    return 17 <= p["lat"] <= 72 and -180 <= p["lon"] <= -64


def color_for(event: str) -> str:
    e = event.lower()
    return "red" if "warning" in e else "orange" if "watch" in e else "yellow"


def short_event(event: str) -> str:
    e = event.upper()
    for a, b in SHORT:
        e = e.replace(a, b)
    return e


def until(iso: str | None, zone) -> str:
    if not iso:
        return ""
    t = dt.datetime.fromisoformat(iso).astimezone(zone)
    h = t.hour % 12 or 12
    m = "" if t.minute == 0 else f":{t.minute:02d}"
    return f"TIL {t:%a}".upper() + f" {h}{m}{'A' if t.hour < 12 else 'P'}"


def alert_grid(a: dict, zone):
    color = color_for(a["event"])
    head = render_lines([f"{{{color}}} WEATHER ALERT {{{color}}}"], rows=1).grid
    body = render_text(a["event"].upper(), rows=3, strict=False).grid      # a blank row, then the event
    tail = render_lines([a["place"][:22], until(a.get("ends"), zone)], rows=2, valign="top").grid
    return head + body + tail


def alerts_screen(alerts: list[dict], zone):
    worst = "red" if any("warning" in a["event"].lower() for a in alerts) else \
        "orange" if any("watch" in a["event"].lower() for a in alerts) else "yellow"
    rows = [f"{{{worst}}} WEATHER ALERTS"]
    for a in alerts[:2]:
        when = until(a.get("ends"), zone)
        rows += [short_event(a["event"])[:22], lr(a["place"][:21 - len(when)], when)]
    if len(alerts) > 2:
        rows.append(f"+{len(alerts) - 2} MORE")
    return render_lines(rows, align="left", valign="top").grid


class NWSPlugin(Plugin):
    name = "nws"
    title = "Weather alerts"
    about = "Weather alerts (National Weather Service; US places only). Warnings at home interrupt the board."
    options = [
        Opt("nws_urgent", DEFAULT_URGENT, "Warnings that get through quiet hours"),
        Opt("nws_skip", [], "Alerts never shown: comma-separated, part of the name (e.g. Frost Advisory)"),
    ]
    uses = ("trip",)                   # US trip destinations get alerts too
    default_interval = 300

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.urgent = [w.lower() for w in self.get("nws_urgent")]
        self.skip = [w.lower() for w in self.get("nws_skip")]

    async def active(self) -> list[dict]:
        """Every active alert for our US places, newest first: [{id, event, place, ends, home}]."""
        out, seen = [], set()
        for place in await all_places(self.settings, self.peers):
            if not in_us(place):
                continue
            data = await self.fetch_json(URL, {"point": f"{place['lat']:.4f},{place['lon']:.4f}"}, ttl=240, headers=HEADERS)
            for f in data.get("features") or []:
                p = f.get("properties") or {}
                event = str(p.get("event") or "")
                if p.get("status") != "Actual" or not event or any(s in event.lower() for s in self.skip):
                    continue
                key = (event, place["name"])
                if key in seen:
                    continue
                seen.add(key)
                out.append({"id": str(p.get("id") or f.get("id")), "event": event, "place": place["name"],
                            "ends": p.get("ends") or p.get("expires"), "home": bool(place.get("home")),
                            "sent": p.get("sent") or ""})
        rank = {"red": 0, "orange": 1, "yellow": 2}
        return sorted(out, key=lambda a: (rank[color_for(a["event"])], not a["home"]))

    async def build(self):
        alerts = await self.active()
        return alerts_screen(alerts, self.settings.zone) if alerts else None

    async def watch(self):
        """A new warning at home interrupts once."""
        seen = set(self.kv("seen", []))
        for a in await self.active():
            if not a["home"] or "warning" not in a["event"].lower() or a["id"] in seen:
                continue
            self.kv_set("seen", (list(seen) + [a["id"]])[-50:])
            urgent = any(u in a["event"].lower() for u in self.urgent)
            await self.alert(f"{a['event']} for {a['place'].title()}", until(a.get("ends"), self.settings.zone).title(),
                             "urgent" if urgent else "high")
            return Message(grid=alert_grid(a, self.settings.zone),
                           priority=PRIORITIES["urgent" if urgent else "high"], hold_seconds=900,
                           ttl_seconds=6 * 3600, key=f"nws:{a['id'][-20:]}", source="plugin:nws",
                           bypass_quiet=urgent)
        return None
