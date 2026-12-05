"""Smoker and meat-probe temps, with a "ready" celebration and pit-temperature alerts.

Sources (VBHUB_SMOKER_SOURCE):
  fireboard  FireBoard Cloud API, any number of FireBoards (set up with scripts/setup-fireboard.sh).
             Each FireBoard that's reporting is its own cook, named by its title in the FireBoard app.
             Channels are named in the FireBoard app too:
               "Pit" (or Ambient, Grill, Smoker, Oven, Air...)  -> pit temperature
               "Brisket 203"                                    -> probe BRISKET, target 203°
               "Channel 3" / unnamed                            -> PROBE 3, no target
             Alarm temperatures set in the FireBoard app count as targets, unless the name has one.
             Rename probes in the app between cooks and the board follows. Channel 0 (fan/drive)
             is skipped. FireBoards listed in VBHUB_FIREBOARD_IGNORE (default: Spark, the instant-read
             thermometer) are never shown.
  meater     MEATER Cloud API (beta): VBHUB_MEATER_EMAIL / VBHUB_MEATER_PASSWORD
  push       anything POSTs to /events/smoker:
             {"device": "Yoder", "pit": 251, "probes": [{"name": "Brisket", "temp": 165, "target": 203}]}

Alerts: a probe reaching its target ("BRISKET IS READY!"), and a pit outside its range for three
readings in a row. Range: VBHUB_SMOKER_PIT_LOW / _HIGH (default 200-300), or per FireBoard with
VBHUB_SMOKER_PIT_RANGES=Yoder:200-300,Kitchen:300-450. Both also go to your phone if alerts are on.

FireBoard allows 17 API calls per 5 minutes per home; this polls once a minute while anything is
cooking and every 5 minutes otherwise, however many FireBoards you have.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time

from .. import effects
from ..options import Opt
from ..render import lr, render_lines
from ..scheduler import Message
from .base import Plugin

log = logging.getLogger("vbhub.smoker")
MEATER = "https://public-api.cloud.meater.com/v1"
FIREBOARD = "https://fireboard.io/api/v1/devices.json"
FRESH_SECONDS = 600
PIT_WORDS = re.compile(r"\b(pit|ambient|grill|smoker|chamber|air|oven|cooker|dome|bbq)\b", re.I)
DEFAULT_LABEL = re.compile(r"^\s*(channel|ch)\s*(\d*|\(null\))\s*$", re.I)
NOISE_WORDS = {"PROBE", "TEMP", "TEMPERATURE", "SENSOR", "THERMOMETER", "MEAT"}
NAME_LEN = 10
TRAILING_TARGET = re.compile(r"^(.*?)[\s:@/-]*(\d{2,3})\s*°?\s*[fc]?\s*$", re.I)
ALERT_KEYS = ("temp_max", "alert_temp_max", "max_temp", "alert_high", "target")


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def progress_bar(temp: float, target: float, start: float = 40.0) -> str:
    frac = max(0.0, min(1.0, (temp - start) / max(1.0, target - start)))
    n = round(frac * 22)
    return "{orange}" * n + "{white}" * (22 - n)


def short_name(name: str, width: int = NAME_LEN) -> str:
    """Fit a name in `width` cells without cutting words: drop filler words, then whole words."""
    words = name.upper().split()
    if len(" ".join(words)) > width:
        kept = [w for w in words if w not in NOISE_WORDS]
        words = kept or words
    out = ""
    for w in words:
        nxt = f"{out} {w}".strip()
        if len(nxt) > width:
            break
        out = nxt
    return out or words[0][:width]


def parse_label(label: str | None, channel: int) -> tuple[str, float | None, bool]:
    """'Brisket 203' -> ('BRISKET', 203.0, False); 'Pit' -> ('PIT', None, True); 'Channel 3' -> ('PROBE 3', None, False)."""
    label = (label or "").strip()
    if not label or DEFAULT_LABEL.match(label) or "(null)" in label.lower():
        return f"PROBE {channel}", None, False
    is_pit = bool(PIT_WORDS.search(label))
    target = None
    m = TRAILING_TARGET.match(label)
    if m and m.group(1).strip() and not re.match(r"(?i)^(probe|ch|channel)$", m.group(1).strip()):
        label, target = m.group(1).strip(), float(m.group(2))   # "Brisket 203" (but "Probe 1" stays a name)
    return short_name(label), (None if is_pit else target), is_pit


def ignored(title: str, ignore: list[str]) -> bool:
    low = title.lower()
    return any(x and x in low for x in ignore)


def real_channel(num: int, label) -> bool:
    """Channel 0 on FireBoards is the fan/drive channel, reported as 'Channel (null)'."""
    return num != 0 and "(null)" not in str(label or "").lower()


def _alert_target(ch: dict) -> float | None:
    """FireBoard's own high-alert setting for a channel, if the API includes one."""
    for key in ALERT_KEYS:
        v = ch.get(key)
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    for a in ch.get("alerts") or []:
        if isinstance(a, dict):
            for key in ALERT_KEYS:
                v = a.get(key)
                if isinstance(v, (int, float)) and v > 0:
                    return float(v)
    return None


def parse_fireboard(devices: list, units: str = "F", ignore: list[str] | None = None) -> dict[str, dict]:
    """devices.json -> {"YODER": {"pit": 251.0, "probes": [...]}} for FireBoards that are reporting."""
    out: dict[str, dict] = {}
    ignore = ["spark"] if ignore is None else ignore
    for i, dev in enumerate(devices or []):
        temps = dev.get("latest_temps") or []          # FireBoard omits readings older than 60 seconds
        title = str(dev.get("title") or f"FireBoard {i + 1}")
        if not temps or ignored(title, ignore):
            continue
        name = short_name(title)
        labels, alert_targets = {}, {}
        for ch in dev.get("channels") or []:
            if isinstance(ch, dict) and ch.get("channel") is not None:
                num = int(ch["channel"])
                labels[num] = ch.get("channel_label") or ch.get("label") or ch.get("name")
                alert_targets[num] = _alert_target(ch)
        pit, probes = None, []
        for t in sorted(temps, key=lambda t: int(t.get("channel") or 0)):
            if t.get("temp") is None:
                continue
            num = int(t.get("channel") or 0)
            if not real_channel(num, labels.get(num)):
                continue
            temp = float(t["temp"])
            is_c = t.get("degreetype") == 1
            if units == "F" and is_c:
                temp = c_to_f(temp)
            elif units == "C" and not is_c:
                temp = (temp - 32) * 5 / 9
            label, target, is_pit = parse_label(labels.get(num), num)
            if is_pit and pit is None:
                pit = temp
                continue
            probes.append({"name": label, "temp": temp, "target": target or alert_targets.get(num), "remaining": None})
        if name in out:                                  # two FireBoards with the same title
            name = f"{name[:8]} {i + 1}"
        out[name] = {"pit": pit, "probes": probes[:4]}
    return out


def describe(devices: list, units: str = "F", ignore: list[str] | None = None) -> list[str]:
    """Human-readable summary for the setup script."""
    lines = []
    ignore = ["spark"] if ignore is None else ignore
    for i, dev in enumerate(devices or []):
        title = dev.get("title") or f"FireBoard {i + 1}"
        if ignored(title, ignore):
            lines.append(f"{title}: ignored (VBHUB_FIREBOARD_IGNORE)")
            continue
        on = bool(dev.get("latest_temps"))
        lines.append(f"{title} (shown as {short_name(title)}): "
                     f"{'reporting now' if on else 'not reporting (off, or no probes in)'}")
        for ch in dev.get("channels") or []:
            if isinstance(ch, dict) and ch.get("channel") is not None:
                raw = ch.get("channel_label") or ch.get("label") or ch.get("name") or ""
                if not real_channel(int(ch["channel"]), raw):
                    continue
                label, target, is_pit = parse_label(raw, int(ch["channel"]))
                target = target or _alert_target(ch)
                kind = "pit temperature" if is_pit else f"probe {label}" + (f", target {target:.0f}°" if target else "")
                lines.append(f"  channel {ch['channel']}: \"{raw}\" -> {kind}")
    return lines or ["No FireBoards found on this account."]


class SmokerPlugin(Plugin):
    name = "smoker"
    title = "Smoker"
    about = "Smoker: fireboard | meater | push (for FireBoard, run scripts/setup-fireboard.sh; it fills these in)"
    options = [
        Opt("smoker_source", "push", "", choices=("fireboard", "meater", "push")),
        Opt("smoker_units", "F", "F or C"),
        Opt("fireboard_token", None, "", kind="secret"),
        Opt("fireboard_ignore", ["Spark"], "FireBoards never shown (comma-separated, part of the title). "
            "Spark is the instant-read thermometer."),
        Opt("smoker_pit_low", 200.0, "Pit alert range, low end"),
        Opt("smoker_pit_high", 300.0, "Pit alert range, high end"),
        Opt("smoker_pit_ranges", [], "Per FireBoard (by its title in the FireBoard app), e.g. Yoder:200-300"),
        Opt("meater_email", "", ""),
        Opt("meater_password", None, "", kind="secret"),
    ]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.source = self.get("smoker_source")
        self.units = self.get("smoker_units").upper()[:1]
        self.pit_low = self.get("smoker_pit_low")
        self.pit_high = self.get("smoker_pit_high")
        self.pit_ranges: dict[str, tuple[float, float]] = {}
        for spec in self.get("smoker_pit_ranges"):
            m = re.match(r"\s*(.+?)\s*:\s*(\d+)\s*-\s*(\d+)\s*$", spec)
            if m:
                self.pit_ranges[short_name(m.group(1))] = (float(m.group(2)), float(m.group(3)))
        self.ignore = [x.lower() for x in self.get("fireboard_ignore")]
        self.devices: dict[str, dict] = {}
        self._token: str | None = None
        self._pit_bad: dict[str, int] = {}
        self._pit_alert_at: dict[str, float] = {}

    # -- intake --
    def _ingest(self, name: str, pit, probes: list[dict]) -> None:
        self.devices[name] = {"pit": pit, "probes": probes[:4], "at": time.time()}

    def active(self) -> list[tuple[str, dict]]:
        now = time.time()
        return [(n, d) for n, d in self.devices.items()
                if now - d["at"] <= FRESH_SECONDS and (d["probes"] or d["pit"] is not None)]

    async def handle_event(self, payload: dict):
        probes = [{"name": short_name(str(p.get("name") or f"PROBE {i + 1}")), "temp": float(p["temp"]),
                   "target": float(p["target"]) if p.get("target") else None,
                   "remaining": int(p["remaining"]) if p.get("remaining") else None}
                  for i, p in enumerate(payload.get("probes") or []) if p.get("temp") is not None]
        name = short_name(str(payload.get("device") or "SMOKER"))
        self._ingest(name, float(payload["pit"]) if payload.get("pit") is not None else None, probes)
        return await self._check()

    async def _poll_meater(self) -> None:
        if not self._token:
            r = await self.http.post(f"{MEATER}/login", json={"email": self.get("meater_email"),
                                                              "password": self.get("meater_password")}, timeout=15)
            r.raise_for_status()
            self._token = r.json()["data"]["token"]
        r = await self.http.get(f"{MEATER}/devices", headers={"Authorization": f"Bearer {self._token}"}, timeout=15)
        if r.status_code == 401:
            self._token = None
            return
        r.raise_for_status()
        conv = c_to_f if self.units == "F" else (lambda x: x)
        probes = []
        for d in (r.json().get("data") or {}).get("devices") or []:
            t = d.get("temperature") or {}
            cook = d.get("cook") or {}
            target = (cook.get("temperature") or {}).get("target")
            probes.append({"name": short_name(str(cook.get("name") or "MEATER")), "temp": conv(float(t.get("internal") or 0)),
                           "target": conv(float(target)) if target else None,
                           "remaining": int((cook.get("time") or {}).get("remaining") or 0) or None})
        if probes:
            self._ingest("MEATER", None, probes)   # MEATER's "ambient" is near the meat, not the pit

    async def _poll_fireboard(self) -> None:
        token = self.get("fireboard_token")
        if not token:
            raise ValueError("set VBHUB_FIREBOARD_TOKEN (run scripts/setup-fireboard.sh)")
        r = await self.http.get(FIREBOARD, headers={"Authorization": f"Token {token}"}, timeout=15)
        if r.status_code == 429:
            log.warning("FireBoard rate limit reached; backing off")
            return
        r.raise_for_status()
        for name, dev in parse_fireboard(r.json(), self.units, self.ignore).items():
            self._ingest(name, dev["pit"], dev["probes"])

    # -- alerts --
    def _range(self, name: str) -> tuple[float, float]:
        return self.pit_ranges.get(name, (self.pit_low, self.pit_high))

    async def _check(self) -> Message | None:
        for name, st in self.active():
            for p in st["probes"]:
                if p.get("target") and p["temp"] >= p["target"]:
                    key = f"ready:{name}:{p['name']}:{int(p['target'])}:{time.strftime('%Y%m%d')}"
                    if not self.kv(key):
                        self.kv_set(key, True)
                        await self.alert(f"{p['name'].title()} is ready", f"{round(p['temp'])}° (target {round(p['target'])}°)")
                        return Message(grid=self._screen(name, st), priority=95, hold_seconds=600, hold_priority=60,
                                       frames=[(effects.framed(f"{p['name']} IS READY!\n{round(p['temp'])}°", "orange", "white"),
                                                effects.transition("wave"))])
            pit = st["pit"]
            if pit is None:
                continue
            low, high = self._range(name)
            bad = "TOO HOT" if pit > high else "TOO COLD" if pit < low else None
            self._pit_bad[name] = self._pit_bad.get(name, 0) + 1 if bad else 0
            if bad and self._pit_bad[name] >= 3 and time.time() - self._pit_alert_at.get(name, 0) > 1200:
                self._pit_alert_at[name] = time.time()
                await self.alert(f"{name.title()} pit {bad.lower()}", f"Pit is at {round(pit)}°")
                return Message(grid=render_lines(["{red}" * 22, f"{name} PIT {bad}", f"{round(pit)}°", "", "", "{red}" * 22]).grid,
                               priority=90, hold_seconds=120)
        return None

    async def watch(self):
        if self.source == "meater":
            await self._poll_meater()
        elif self.source == "fireboard":
            await self._poll_fireboard()
        return await self._check()

    def next_sleep(self) -> float:
        if self.source == "push":
            return 60
        return 60 if self.active() else 300

    # -- display --
    def _screen(self, name: str, st: dict):
        head = lr(f"{{orange}} {name}", f"PIT {round(st['pit'])}°" if st["pit"] is not None else "")
        lines = [head]
        for p in st["probes"][:3]:
            right = f"{round(p['temp'])}/{round(p['target'])}°" if p.get("target") else f"{round(p['temp'])}°"
            lines.append(lr(p["name"][:10], right))
        first = next((p for p in st["probes"] if p.get("target")), None)
        if first and first.get("remaining"):
            h, m = divmod(int(first["remaining"]) // 60, 60)
            lines.append(f"{first['name'][:10]} {h}H{m:02d}M LEFT")
        while len(lines) < 5:
            lines.append("")
        lines = lines[:5]
        lines.append(progress_bar(first["temp"], first["target"]) if first else "")
        return render_lines(lines, align="left").grid

    async def build(self):
        cooks = self.active()
        if not cooks:
            return None   # nothing cooking: skipped in the rotation
        name, st = cooks[self.next_turn() % len(cooks)]
        return self._screen(name, st)


if __name__ == "__main__":   # describe a devices.json from stdin
    from ..options import get
    ig = [x.lower() for x in get("fireboard_ignore")]
    print("\n".join(describe(json.load(sys.stdin), ignore=ig)))
