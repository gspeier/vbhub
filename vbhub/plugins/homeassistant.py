"""Home Assistant: a screen of the sensors you pick, and alerts when something changes.

  {blue} HOME
  OUTSIDE            28°F
  GARAGE           CLOSED
  FRONT DOOR       LOCKED
  BASEMENT           64°F

An alert interrupts once each time the entity changes into that state. (Home Assistant can also
push to the board itself: an automation that POSTs to /message, see the README.)
"""
from __future__ import annotations

import logging

from ..options import Opt
from ..render import lr, render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .base import Plugin

log = logging.getLogger("vbhub.homeassistant")
WORDS = {"on": "ON", "off": "OFF", "open": "OPEN", "closed": "CLOSED", "locked": "LOCKED",
         "unlocked": "UNLOCKED", "home": "HOME", "not_home": "AWAY", "unavailable": "--", "unknown": "--"}
DOORS = {"door", "garage_door", "window", "opening", "garage"}


def parse_pairs(spec: str, sep: str = ":") -> list[tuple[str, str]]:
    out = []
    for part in (spec or "").split(","):
        left, _, label = part.strip().partition(sep)
        if left.strip():
            out.append((left.strip(), label.strip().upper() or left.strip().split(".")[-1].replace("_", " ").upper()))
    return out


def parse_alerts(spec: str) -> list[tuple[str, str, str]]:
    """'cover.garage=open:GARAGE IS OPEN' -> (entity, state, text)."""
    out = []
    for part in (spec or "").split(","):
        cond, _, text = part.strip().partition(":")
        entity, _, state = cond.partition("=")
        if entity.strip() and state.strip():
            out.append((entity.strip(), state.strip().lower(), text.strip().upper() or f"{entity} {state}".upper()))
    return out


def show_state(s: dict) -> str:
    state = str(s.get("state", ""))
    attrs = s.get("attributes") or {}
    if attrs.get("device_class") in DOORS and state in ("on", "off"):
        return "OPEN" if state == "on" else "CLOSED"
    if state.lower() in WORDS:
        return WORDS[state.lower()]
    unit = str(attrs.get("unit_of_measurement") or "")
    try:
        num = float(state)
        text = str(round(num)) if abs(num) >= 10 or num == int(num) else f"{num:.1f}"
    except ValueError:
        text = state.upper().replace("_", " ")
    if unit in ("°F", "°C"):
        return f"{text}°{unit[-1]}"
    return f"{text}{'%' if unit == '%' else ''}"


class HomeAssistantPlugin(Plugin):
    name = "homeassistant"
    title = "Home"
    about = "Home Assistant: a HOME screen of the entities you list, and alerts when one changes"
    options = [
        Opt("ha_url", "http://homeassistant.local:8123", ""),
        Opt("ha_token", None, "Profile > Security > Long-lived access tokens", kind="secret"),
        Opt("ha_entities", "", "entity:LABEL, comma-separated, e.g. sensor.outdoor_temperature:OUTSIDE,"
            "cover.garage_door:GARAGE"),
        Opt("ha_alerts", "", "entity=state:TEXT, comma-separated, e.g. cover.garage_door=open:GARAGE IS OPEN"),
    ]
    default_interval = 30

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.url = self.get("ha_url").rstrip("/")
        self.token = self.get("ha_token")
        self.entities = parse_pairs(self.get("ha_entities"))
        self.alerts = parse_alerts(self.get("ha_alerts"))

    async def state(self, entity: str) -> dict:
        if not self.token:
            raise ValueError("set VBHUB_HA_TOKEN")
        r = await self.http.get(f"{self.url}/api/states/{entity}", timeout=10,
                                headers={"Authorization": f"Bearer {self.token}"})
        r.raise_for_status()
        return r.json()

    async def build(self):
        if not self.entities:
            raise ValueError("set VBHUB_HA_ENTITIES")
        lines = ["{blue} HOME"]
        for entity, label in self.entities[:5]:
            try:
                value = show_state(await self.state(entity))
            except Exception as e:  # noqa: BLE001
                log.warning("homeassistant: %s failed: %s", entity, e)
                value = "--"
            lines.append(lr(label[: 21 - len(value)], value))
        return render_lines(lines, align="left").grid

    async def watch(self):
        if not self.alerts or not self.token:
            return None
        last = self.kv("last", {})
        out = None
        for entity, want, text in self.alerts:
            try:
                now = str((await self.state(entity)).get("state", "")).lower()
            except Exception as e:  # noqa: BLE001
                log.debug("homeassistant: %s failed: %s", entity, e)
                continue
            before = last.get(entity)
            last[entity] = now
            if out is None and now == want and before is not None and before != want:
                await self.alert(text.title(), "From Home Assistant")
                out = Message(grid=render_lines(["{blue}{blue} HOME {blue}{blue}"], rows=1).grid
                              + render_text(text, rows=5).grid, priority=PRIORITIES["high"],
                              hold_seconds=300, ttl_seconds=1800, key=f"ha:{entity}")
        self.kv_set("last", last)
        return out
