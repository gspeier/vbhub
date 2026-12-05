"""Apple Health: activity rings and workout celebrations, pushed from each person's iPhone.

Apple Health has no cloud API, and Apple doesn't let apps read a friend's shared Activity, so
each person's iPhone sends their own numbers with a Shortcut (docs/health.md):

  POST /events/health
  {"move": 430, "exercise": 35, "stand": 9,
   "workout_type": "Running", "workout_minutes": 42, "workout_distance": "5.1 mi",
   "workout_end": "Dec 2, 2026 at 6:15 PM"}

Every field is optional; send the day's totals so far, as often as you like. Totals only go up
during a day, so a late or repeated send never makes a ring shrink.

What the board does:
  - In the rotation, a rings screen: a row of red/green/blue bars (Move, Exercise, Stand) per
    person against their goals, the numbers when there's room, and today's latest workouts.
    Skipped on days nobody has sent anything.
  - A new workout of at least VBHUB_HEALTH_MIN_MINUTES gets a confetti celebration with the
    person's streak (days in a row with that much exercise).
  - Closing all three rings gets a celebration, once a day.

Who: people with a "health" entry in family.json (their goals live there too). A Health key or
Cloudflare service token files data under its own person, whatever name the Shortcut sends.

Older Shortcuts that send just {"person", "minutes", "type"} still get the celebration as before.
"""
from __future__ import annotations

import datetime as dt
import random
import re

from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin

RAINBOW = ["red", "orange", "yellow", "green", "blue", "violet"]
DEFAULT_CHEERS = ["WAY TO GO", "CRUSHED IT", "NICE WORK", "BEAST MODE", "YOU ROCK", "KEEP IT UP"]
RINGS = (("move", "red"), ("exercise", "green"), ("stand", "blue"))
RING_FIELDS = ("move", "exercise", "stand", "workout_type", "workout_minutes", "workout_distance", "workout_end")
BAR = 4                     # tiles per ring bar: each tile is a quarter of the goal
NAME_COLS = 8               # name column on the rings screen (7 letters and a space)


def _number(v) -> float:
    m = re.search(r"\d+(?:\.\d+)?", str(v or "").replace(",", ""))
    return float(m.group()) if m else 0.0


def minutes_of(v) -> float:
    """A duration as minutes: 42, "42 min", "1 hr 5 min", "0:42:10", or seconds (2520, "2520 s")."""
    s = str(v or "").strip().lower()
    if not s:
        return 0.0
    if re.fullmatch(r"\d+(:\d+){1,2}(\.\d+)?", s):
        parts = [float(x) for x in s.split(":")]
        return parts[0] * 60 + parts[1] + parts[2] / 60 if len(parts) == 3 else parts[0] + parts[1] / 60
    total, units = 0.0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]*)", s):
        n = float(num)
        if unit.startswith("h"):
            total, units = total + n * 60, True
        elif unit.startswith("s"):
            total, units = total + n / 60, True
        else:
            total, units = total + n, units or unit.startswith("m")
    return total / 60 if not units and total > 600 else total   # a bare number over 10 hours is seconds


def distance_of(v) -> str:
    """'5.1 MI' / '10 KM' from "5.12 mi", "10.0 km" or a bare number (miles). Blank if none."""
    n = _number(v)
    if n <= 0:
        return ""
    unit = "KM" if re.search(r"km|kilomet", str(v).lower()) else "MI"
    return f"{n:.1f}".rstrip("0").rstrip(".") + " " + unit


def clean_type(t) -> str:
    t = re.sub(r"^HKWorkoutActivityType", "", str(t or ""))
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t)
    return t.strip().upper()


def confetti_row(offset: int = 0) -> str:
    return "".join("{" + RAINBOW[(i + offset) % len(RAINBOW)] + "}" for i in range(22))


def compose(person: str, minutes: float, wtype: str, streak: int, cheer: str) -> list[str]:
    name = person.upper()
    head = f"{cheer} {name}!"
    content = [head] if len(head) <= 22 else [f"{cheer}!", f"{name}!"]
    content.append(f"{round(minutes)} MIN {wtype}".strip()[:22])
    if streak > 1:
        content.append(f"{streak} DAY STREAK")
    while len(content) < 4:  # keep content centered between the confetti rows
        content.insert(0, "") if len(content) % 2 else content.append("")
    return [confetti_row(0)] + content[:4] + [confetti_row(3)]


UNITS = ("CALS", "MINS", "HRS")


def bar(value, goal: float, color: str) -> str:
    if value is None:
        return " " * BAR
    filled = min(BAR, int(float(value) / goal * BAR)) if goal > 0 else 0
    return ("{" + color + "}") * filled + " " * (BAR - filled)


def rings_rows(people: list[dict]) -> list[str]:
    """people: [{"name", "goals", "move", "exercise", "stand", "workout"}] -> rows for render_lines."""
    rows = ["TODAY".ljust(NAME_COLS) + "MOVE EXER STND"]
    with_numbers = len(people) <= 2
    for p in people[:5]:
        rows.append(p["name"][:NAME_COLS - 1].ljust(NAME_COLS)
                    + " ".join(bar(p.get(k), p["goals"][k], c) for k, c in RINGS))
        if with_numbers:
            nums = ["" if p.get(k) is None else str(min(9999, round(p[k]))) for k, _ in RINGS]
            rows.append(" " * NAME_COLS + " ".join(n.rjust(BAR) for n in nums))
    units = " " * NAME_COLS + " ".join(u.rjust(BAR) for u in UNITS)
    workouts = sum(1 for p in people if p.get("workout"))
    if with_numbers and len(rows) + min(workouts, 6 - len(rows)) < 6:
        rows.append(units)                             # once, under the last numbers; a workout line wins the room
    for p in people:
        w = p.get("workout")
        if len(rows) >= 6 or not w:
            continue
        left = f"{p['name']}: {w.get('type') or 'WORKOUT'}"
        mins = f"{round(w['minutes'])}M" if w.get("minutes") else ""
        right = " ".join(x for x in (w.get("distance", ""), mins) if x)
        if len(left) + len(right) + 1 > 22:
            right = mins                              # drop the distance before cutting the workout's name
        room = 22 - len(right) - (1 if right else 0)
        rows.append(lr(left[:room], right) if right else left[:22])
    return rows


class HealthPlugin(Plugin):
    name = "health"
    title = "Activity rings"
    about = "Apple Health: activity rings and workout celebrations, sent from each iPhone (docs/health.md). " \
            "Who's shown, their goals and their keys are in family.json."
    options = [
        Opt("health_goals", ["500", "30", "12"], "Default goals: move calories, exercise minutes, stand hours"),
        Opt("health_min_minutes", 10.0, "Smallest workout worth celebrating, and a streak day", low=0),
        Opt("health_cheers", DEFAULT_CHEERS, "Cheers for celebrations, comma-separated"),
    ]
    rotation = True             # the rings screen; skipped when nobody has sent anything today
    default_event_hold = 3600

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.family = None      # set by the app: family.json, for who's shown and their goals
        g = [_number(x) for x in self.get("health_goals")]
        g += [0.0] * 3
        self.default_goals = {k: (g[i] if g[i] > 0 else d) for i, (k, d) in
                              enumerate((("move", 500.0), ("exercise", 30.0), ("stand", 12.0)))}
        self.min_minutes = self.get("health_min_minutes")

    def _cheer(self) -> str:
        cheers = [c.upper() for c in self.get("health_cheers")]
        # random only picks which cheer to show; nothing security-related
        return random.choice(cheers or ["NICE WORK"])  # nosec B311

    def _listed(self) -> list[dict] | None:
        """family.json's Health people, or None if nobody is set up (then anyone posted is shown)."""
        people = self.family.health_people() if self.family else []
        return people or None

    def _goals(self, name: str) -> dict:
        for p in self._listed() or []:
            if p["name"] == name:
                return {**self.default_goals, **p["health"]["goals"]}
        return dict(self.default_goals)

    @staticmethod
    def _slug(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "someone"

    # ---- events ----------------------------------------------------------------------------
    async def handle_event(self, payload: dict):
        person = str(payload.get("person") or "").strip()
        if not person:
            raise ValueError("payload needs a 'person'")
        today = self.today()
        day = dt.date.fromisoformat(str(payload["date"])[:10]) if payload.get("date") else today
        if any(k in payload for k in RING_FIELDS):
            return self._rings_event(person.upper(), payload, day)
        return self._legacy_event(person, payload, day)

    def _legacy_event(self, person: str, payload: dict, day: dt.date):
        """{"person", "minutes", "type"}: celebrate whenever the day's total goes up."""
        minutes = _number(payload.get("minutes"))
        if minutes < self.min_minutes:
            return None
        key = f"health:{person.lower()}"
        st = self.store.kv_get(key, {}) if self.store else {}
        last = dt.date.fromisoformat(st["last_date"]) if st.get("last_date") else None
        if last == day:
            if minutes <= st.get("celebrated_minutes", 0):
                return None  # already celebrated this much today
            streak = st.get("streak", 1)
        elif last == day - dt.timedelta(days=1):
            streak = st.get("streak", 0) + 1
        else:
            streak = 1
        if self.store:
            self.store.kv_set(key, {"last_date": day.isoformat(), "streak": streak, "celebrated_minutes": minutes})
        return compose(person, minutes, clean_type(payload.get("type")), streak, self._cheer())

    def _streak(self, slug: str, day: dt.date, exercise: float) -> int:
        """Days in a row with at least min_minutes of exercise, counting today if it qualifies."""
        st = self.kv(f"streak:{slug}", {})
        last = dt.date.fromisoformat(st["last"]) if st.get("last") else None
        streak = st.get("n", 0)
        if exercise >= self.min_minutes and last != day:
            streak = streak + 1 if last == day - dt.timedelta(days=1) else 1
            self.kv_set(f"streak:{slug}", {"last": day.isoformat(), "n": streak})
        elif last not in (day, day - dt.timedelta(days=1)):
            streak = 0
        return streak

    def _rings_event(self, name: str, payload: dict, day: dt.date):
        slug = self._slug(name)
        old = self.kv(f"rings:{slug}", {})
        same_day = old.get("date") == day.isoformat()
        st = dict(old) if same_day else {"date": day.isoformat()}
        for k in ("move", "exercise", "stand"):
            raw = payload.get(k, payload.get("minutes") if k == "exercise" else None)
            if raw is not None and str(raw).strip() != "":
                st[k] = max(_number(raw), st.get(k) or 0)          # totals only go up during a day
        new_workout = None
        if payload.get("workout_type") or payload.get("workout_minutes"):
            w = {"type": clean_type(payload.get("workout_type")) or "WORKOUT",
                 "minutes": minutes_of(payload.get("workout_minutes")),
                 "distance": distance_of(payload.get("workout_distance"))}
            w["id"] = str(payload.get("workout_end") or f"{w['type']}-{round(w['minutes'])}")[:60]
            if w["id"] not in st.get("celebrated", []):
                new_workout = w
            st["workout"] = w
        index = self.kv("rings:people", [])
        if name not in index:
            self.kv_set("rings:people", index + [name])

        streak = self._streak(slug, day, st.get("exercise") or 0)
        goals = self._goals(name)
        out = None
        if new_workout and new_workout["minutes"] >= self.min_minutes:
            st["celebrated"] = (st.get("celebrated", []) + [new_workout["id"]])[-10:]
            out = compose(name, new_workout["minutes"], new_workout["type"], streak, self._cheer())
        elif (not st.get("all_closed") and all(st.get(k) is not None for k, _ in RINGS)
              and all(st[k] >= goals[k] for k, _ in RINGS)):
            st["all_closed"] = True
            head = f"{name} CLOSED"
            out = [confetti_row(0), "", head[:22], "ALL THREE RINGS!", "", confetti_row(3)]
        self.kv_set(f"rings:{slug}", st)
        return out

    # ---- rotation --------------------------------------------------------------------------
    def today_people(self) -> list[dict]:
        listed = self._listed()
        names = [p["name"] for p in listed] if listed else self.kv("rings:people", [])
        today, out = self.today().isoformat(), []
        for name in names:
            st = self.kv(f"rings:{self._slug(name)}", {})
            if st.get("date") != today:
                continue
            out.append({"name": name, "goals": self._goals(name), "move": st.get("move"),
                        "exercise": st.get("exercise"), "stand": st.get("stand"), "workout": st.get("workout")})
        return out

    async def build(self):
        people = self.today_people()
        if not people:
            return None
        return render_lines(rings_rows(people), align="left", valign="top").grid
