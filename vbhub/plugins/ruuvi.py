"""Ruuvi sensors: from your Ruuvi Gateway on the home network (its /history page), or from Ruuvi Cloud
when the Gateway is somewhere else (VBHUB_RUUVI_SOURCE=cloud; run scripts/setup-ruuvi-cloud.sh once).

  {green} SENSORS
  INSIDE           68° 35%
  GARAGE           31° 62%
  FREEZER          -2°
  BASEMENT    NO SIGNAL

Name your sensors with VBHUB_RUUVI_SENSORS=INSIDE=9C2C,GARAGE=1A2B: the four characters are the end of
each sensor's MAC address, the same ones in its default name in the Ruuvi Station app ("Ruuvi 9C2C").
Left blank, every sensor shows: under the name you gave it in Ruuvi Station (cloud), or its default name.

Alerts (VBHUB_RUUVI_ALERTS=FREEZER>10,GARAGE<32,BASEMENT>60%): temperatures in your weather units, a %
means humidity. A sensor out of range on two checks in a row interrupts the board once and goes to your
phone; you hear again when it's back in range. A sensor silent for VBHUB_RUUVI_SILENT_MINUTES (dead
battery, out of range) gets one phone alert. The morning summary gets a line for the first one or two
sensors (or the ones in VBHUB_RUUVI_MORNING).
"""
from __future__ import annotations

import logging
import re
import time

from ..config import Settings
from ..options import Opt, SettingError
from ..render import cell_len, lr, render_lines, render_text
from ..scheduler import PRIORITIES, Message
from .base import Plugin, Screens

log = logging.getLogger("vbhub.ruuvi")
ROWS = 5                                  # sensors per screen, under the title
CLOUD = "https://network.ruuvi.com"
_ALERT = re.compile(r"^\s*(.+?)\s*([<>])\s*(-?\d+(?:\.\d+)?)\s*(%?)\s*$")


def short_id(mac: str) -> str:
    """'AA:BB:CC:DD:9C:2C' -> '9C2C', as in the Ruuvi Station app's default sensor names."""
    return re.sub(r"[^0-9A-F]", "", mac.upper())[-4:]


def decode(hexdata: str) -> dict | None:
    """A RuuviTag's raw broadcast (as Ruuvi Cloud stores it) -> {'t': °C, 'h': %, 'v': volts}, or None.
    Reads data formats 5 (RAWv2, current tags) and 3 (RAWv1, older firmware)."""
    s = (hexdata or "").upper()
    at = s.find("FF9904")                    # manufacturer data from Ruuvi Innovations (0x0499)
    try:
        raw = bytes.fromhex(s[at + 6:] if at >= 0 else s)
    except ValueError:                       # not hex, or cut short
        return None
    if len(raw) >= 15 and raw[0] == 5:
        t = int.from_bytes(raw[1:3], "big", signed=True)
        h = int.from_bytes(raw[3:5], "big")
        power = int.from_bytes(raw[13:15], "big")
        if t == -32768:
            return None
        return {"t": t * 0.005, "h": None if h == 0xFFFF else h * 0.0025,
                "v": None if power >> 5 == 2047 else ((power >> 5) + 1600) / 1000}
    if len(raw) >= 14 and raw[0] == 3:
        t = (raw[2] & 0x7F) + raw[3] / 100
        return {"t": -t if raw[2] & 0x80 else t, "h": raw[1] / 2,
                "v": int.from_bytes(raw[12:14], "big") / 1000}
    return None


def parse_sensors(spec: str) -> list[tuple[str, str]]:
    """'INSIDE=9C2C, GARAGE=aa:bb:cc:dd:1a:2b' -> [('INSIDE', '9C2C'), ('GARAGE', '1A2B')]."""
    out = []
    for part in (spec or "").split(","):
        name, _, mac = part.partition("=")
        if name.strip() and mac.strip():
            out.append((name.strip().upper(), short_id(mac)))
    return out


def parse_alerts(spec: str) -> list[tuple[str, str, float, str]]:
    """'FREEZER>10, BASEMENT>60%' -> [('FREEZER', '>', 10.0, 'temperature'), ('BASEMENT', '>', 60.0, 'humidity')]."""
    out = []
    for part in (spec or "").split(","):
        if not part.strip():
            continue
        hit = _ALERT.match(part)
        if not hit:
            raise SettingError(f"can't read the Ruuvi alert {part.strip()!r}; write it like FREEZER>10 or BASEMENT>60%")
        out.append((hit[1].upper(), hit[2], float(hit[3]), "humidity" if hit[4] else "temperature"))
    return out


class RuuviPlugin(Plugin):
    name = "ruuvi"
    title = "Sensors"
    about = "Ruuvi sensors, from your Ruuvi Gateway on the home network or from Ruuvi Cloud"
    options = [
        Opt("ruuvi_source", "gateway", "gateway: read the Gateway on your home network; cloud: read Ruuvi Cloud "
            "(for a Gateway somewhere else; run scripts/setup-ruuvi-cloud.sh)", choices=("gateway", "cloud")),
        Opt("ruuvi_host", None, "The Gateway's IP address or name, e.g. 192.168.1.60 or ruuvigateway9c2c.local"),
        Opt("ruuvi_token", None, "The Gateway's bearer token (its Access Settings page), if you set one",
            kind="secret"),
        Opt("ruuvi_cloud_token", None, "Ruuvi Cloud sign-in, filled in by scripts/setup-ruuvi-cloud.sh",
            kind="secret"),
        Opt("ruuvi_sensors", "", "NAME=last 4 of the MAC, comma-separated, e.g. INSIDE=9C2C,GARAGE=1A2B "
            "(blank = every sensor the Gateway hears)"),
        Opt("ruuvi_alerts", "", "NAME>value or NAME<value, comma-separated; % means humidity, e.g. "
            "FREEZER>10,GARAGE<32,BASEMENT>60%"),
        Opt("ruuvi_silent_minutes", 60, "Phone alert when a sensor hasn't been heard for this long (0 = off)",
            low=0),
        Opt("ruuvi_morning", "", "Sensors for the morning summary line, up to two (blank = the first one or two)"),
        Opt("ruuvi_title", "SENSORS", "The screen's title"),
    ]
    default_interval = 60

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.cloud = self.get("ruuvi_source") == "cloud"
        self.host = (self.get("ruuvi_host") or "").strip().rstrip("/")
        self.token = self.get("ruuvi_token")
        self.cloud_token = self.get("ruuvi_cloud_token")
        if self.cloud and Settings.raw("ruuvi_interval") is None:
            self.interval = 300                 # Ruuvi Cloud: every 5 minutes is plenty, and polite
        self.names = parse_sensors(self.get("ruuvi_sensors"))
        self.alerts = parse_alerts(self.get("ruuvi_alerts"))
        known = {n for n, _ in self.names}
        for who, *_ in self.alerts:
            if known and who not in known:
                raise SettingError(f"VBHUB_RUUVI_ALERTS names {who}, which isn't in VBHUB_RUUVI_SENSORS")
        self.silent = float(self.get("ruuvi_silent_minutes")) * 60
        self.morning = [n.strip().upper() for n in (self.get("ruuvi_morning") or "").split(",") if n.strip()][:2]
        self.fahrenheit = self.get("weather_units") == "fahrenheit"
        self.heading = str(self.get("ruuvi_title") or "SENSORS").upper()
        self._fetched = 0.0

    # -- reading the Gateway --
    async def fetch(self) -> dict:
        """The latest readings, merged into what's remembered: {short id: reading}."""
        seen = dict(self.kv("seen", {}) or {})
        if time.time() - self._fetched < 20:            # build and watch share one poll
            return seen
        for sid, r in (await (self._cloud() if self.cloud else self._gateway())).items():
            if float(r["at"]) >= float((seen.get(sid) or {}).get("at", 0)):
                seen[sid] = r
        self._fetched = time.time()
        self.kv_set("seen", seen)
        return seen

    async def _cloud(self) -> dict:
        if not self.cloud_token:
            raise ValueError("run scripts/setup-ruuvi-cloud.sh to sign in to Ruuvi Cloud")
        r = await self.http.get(f"{CLOUD}/sensors-dense", timeout=20,
                                params={"measurements": "true", "sharedToMe": "true", "mode": "dense"},
                                headers={"Authorization": f"Bearer {self.cloud_token}"})
        if r.status_code in (401, 403):
            raise ValueError("Ruuvi Cloud didn't accept the sign-in: run scripts/setup-ruuvi-cloud.sh again")
        r.raise_for_status()
        out = {}
        for sensor in ((r.json().get("data") or {}).get("sensors") or []):
            latest = max(sensor.get("measurements") or [], key=lambda m: float(m.get("timestamp") or 0),
                         default=None)
            reading = decode(latest.get("data", "")) if latest else None
            if reading is None:
                continue
            reading["t"] += float(sensor.get("offsetTemperature") or 0)
            if reading["h"] is not None:
                reading["h"] += float(sensor.get("offsetHumidity") or 0)
            name = str(sensor.get("name") or "").strip().upper()
            out[short_id(sensor.get("sensor", ""))] = {**reading, "at": float(latest["timestamp"]),
                                                       **({"name": name} if name else {})}
        return out

    async def _gateway(self) -> dict:
        if not self.host:
            raise ValueError("set VBHUB_RUUVI_HOST to your Ruuvi Gateway's address")
        url = self.host if self.host.startswith("http") else f"http://{self.host}"
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        r = await self.http.get(f"{url}/history", headers=headers, timeout=10)
        if r.status_code in (401, 403) or "auth.html" in str(r.headers.get("location", "")):
            raise ValueError("the Gateway refused the request: check VBHUB_RUUVI_TOKEN against its Access Settings")
        r.raise_for_status()
        out = {}
        for mac, t in ((r.json().get("data") or {}).get("tags") or {}).items():
            if t.get("temperature") is None:              # not a Ruuvi sensor, or not decoded
                continue
            out[short_id(mac)] = {"t": float(t["temperature"]), "h": t.get("humidity"), "v": t.get("voltage"),
                                  "at": float(t.get("timestamp") or time.time())}
        return out

    def sensors(self, seen: dict) -> list[tuple[str, dict | None]]:
        """(name, reading or None) in the order you listed them, or every heard sensor if you didn't."""
        if self.names:
            return [(name, seen.get(sid)) for name, sid in self.names]
        named = [(r.get("name") or f"RUUVI {sid}", r) for sid, r in seen.items()]
        return sorted(named, key=lambda x: x[0])

    def temp(self, celsius: float) -> float:
        return celsius * 9 / 5 + 32 if self.fahrenheit else celsius

    def reading(self, r: dict | None, now: float | None = None) -> str:
        if r is None or (self.silent and (now or time.time()) - float(r["at"]) > self.silent):
            return "NO SIGNAL"
        out = f"{round(self.temp(r['t']))}°"
        if r.get("h") is not None:
            out += f" {round(float(r['h']))}%"
        return out

    def out_of_range(self, name: str, r: dict | None) -> str | None:
        """The first alert this reading breaks, as text for the board ('FREEZER IS 14°'), or None."""
        if r is None:
            return None
        for who, op, limit, what in self.alerts:
            if who != name:
                continue
            value = self.temp(r["t"]) if what == "temperature" else r.get("h")
            if value is None:
                continue
            if (op == ">" and value > limit) or (op == "<" and value < limit):
                unit = "°" if what == "temperature" else "% HUMIDITY"
                return f"{name} IS {round(value)}{unit}"
        return None

    # -- the screen --
    async def build(self):
        rows = self.sensors(await self.fetch())
        if not rows:
            return None
        pages = []
        for i in range(0, len(rows), ROWS):
            lines = [f"{{green}} {self.heading}"]
            for name, r in rows[i:i + ROWS]:
                value = self.reading(r)
                flag = "{red}" if self.out_of_range(name, r) else ""
                room = 21 - cell_len(value) - (1 if flag else 0)      # the red tile takes one cell
                lines.append(lr(flag + name[:room], value))
            pages.append(render_lines(lines, align="left").grid)
        return Screens(*pages) if len(pages) > 1 else pages[0]

    async def morning_lines(self, today=None) -> list[str]:
        rows = self.sensors(await self.fetch())
        if self.morning:
            rows = [(n, r) for n, r in rows if n in self.morning]
        rows = [(n, r) for n, r in rows if self.reading(r) != "NO SIGNAL"][:2]
        if not rows:
            return []
        if len(rows) == 1:
            name, r = rows[0]
            return [lr(name[:12], self.reading(r))]
        (a, ra), (b, rb) = rows
        left, right = f"{a[:7]} {round(self.temp(ra['t']))}°", f"{b[:7]} {round(self.temp(rb['t']))}°"
        return [lr(left, right)]

    # -- alerts --
    async def watch(self):
        seen = await self.fetch()
        state = dict(self.kv("alerts", {}) or {})
        now, out = time.time(), None
        for name, r in self.sensors(seen):
            s = state.setdefault(name, {"bad": 0, "sent": False, "silent": False})
            if self.silent and r is not None:
                quiet = now - float(r["at"]) > self.silent
                if quiet and not s["silent"]:
                    await self.alert(f"{name.title()} sensor is silent",
                                     f"Not heard for {int(self.silent // 60)} minutes: battery or range?")
                s["silent"] = quiet
                if quiet:
                    continue
            problem = self.out_of_range(name, r)
            s["bad"] = s["bad"] + 1 if problem else 0
            if problem and s["bad"] >= 2 and not s["sent"]:
                s["sent"] = True
                await self.alert(problem.title(), "From the Ruuvi sensors")
                if out is None:
                    out = Message(grid=render_lines([f"{{red}}{{red}} {self.heading} {{red}}{{red}}"], rows=1).grid
                                  + render_text(problem, rows=5).grid, priority=PRIORITIES["high"],
                                  hold_seconds=300, ttl_seconds=1800, key=f"ruuvi:{name}")
            elif not problem and s["sent"]:
                s["sent"] = False
                await self.alert(f"{name.title()} is back to {self.reading(r)}", "From the Ruuvi sensors", "default")
        self.kv_set("alerts", state)
        return out
