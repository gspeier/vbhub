"""Every setting, declared once: its name, type, default and a line of help.

Settings live in the environment (and .env) as VBHUB_<NAME>. Each plugin declares its own in an
`options` list; settings the whole hub uses are declared in CORE below. From the declarations:

  - Settings.get(name) returns the value already converted (a number, a list, True/False...).
  - A value that can't be read stops only what uses it, with a message naming the setting.
  - .env.example is generated (python -m vbhub.docs), so the docs can't drift from the code.
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from typing import Any, Callable

KINDS = ("str", "int", "float", "bool", "list", "time", "range", "window", "secret")
_UNSET = object()


class SettingError(ValueError):
    """A setting is set to something the hub can't use. The message names it and says why."""


def _bool(v: str) -> bool:
    s = v.strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError("use true or false")


def _time(v: str) -> dt.time:
    try:
        return dt.time.fromisoformat(v.strip())
    except ValueError:
        raise ValueError("use a 24-hour time like 06:30") from None


def _range(v: str) -> tuple[int, int]:
    lo, _, hi = v.strip().partition("-")
    try:
        a, b = int(lo), int(hi or lo)
    except ValueError:
        raise ValueError("use two whole numbers like 14-56") from None
    if a > b:
        raise ValueError("the first number must not be bigger than the second")
    return a, b


def _window(v: str) -> str:
    a, sep, b = v.strip().partition("-")
    try:
        if not sep:
            raise ValueError
        dt.time.fromisoformat(a.strip()), dt.time.fromisoformat(b.strip())
    except ValueError:
        raise ValueError("use two 24-hour times like 22:00-07:00") from None
    return f"{a.strip()}-{b.strip()}"


def _list(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


def _int(v: str) -> int:
    try:
        return int(v.strip())
    except ValueError:
        raise ValueError("use a whole number") from None


def _float(v: str) -> float:
    try:
        return float(v.strip())
    except ValueError:
        raise ValueError("use a number") from None


PARSERS: dict[str, Callable[[str], Any]] = {
    "str": str.strip, "secret": str.strip, "int": _int, "float": _float, "bool": _bool,
    "list": _list, "time": _time, "range": _range, "window": _window,
}


@dataclass
class Opt:
    """One setting. `name` is the part after VBHUB_, in lower case."""
    name: str
    default: Any = None
    help: str = ""
    kind: str = ""                  # inferred from the default when left out
    choices: tuple = ()             # allowed values (compared in lower case)
    blank: Any = _UNSET             # the value when set but empty (default: same as unset)
    low: float | None = None        # smallest number allowed
    high: float | None = None
    example: str | None = None      # what .env.example shows (default: the default)
    advanced: bool = False          # listed in .env.example commented out
    group: str = field(default="", compare=False)     # filled in from where it's declared

    def __post_init__(self):
        self.name = self.name.lower()
        if not self.kind:
            d = self.default
            self.kind = ("bool" if isinstance(d, bool) else "int" if isinstance(d, int)
                         else "float" if isinstance(d, float) else "list" if isinstance(d, (list, tuple))
                         else "time" if isinstance(d, dt.time) else "str")
        if self.kind not in KINDS:
            raise ValueError(f"unknown kind {self.kind!r} for {self.name}")

    @property
    def env(self) -> str:
        return f"VBHUB_{self.name.upper()}"

    def parse(self, raw: str | None):
        if raw is None:
            return self.default
        if raw.strip() == "":
            return self.default if self.blank is _UNSET else self.blank
        try:
            value = PARSERS[self.kind](raw)
        except ValueError as e:
            raise SettingError(f"{self.env}={raw.strip()!r}: {e}") from None
        if self.choices and str(value).lower() not in {str(c).lower() for c in self.choices}:
            raise SettingError(f"{self.env}={raw.strip()!r}: use one of {', '.join(map(str, self.choices))}")
        if self.kind == "str" and self.choices:
            value = value.lower()
        for bound, bad in ((self.low, lambda x: x < self.low), (self.high, lambda x: x > self.high)):
            if bound is not None and isinstance(value, (int, float)) and bad(value):
                raise SettingError(f"{self.env}={raw.strip()!r}: must be between {self.low} and {self.high}")
        return value

    def shown(self) -> str:
        """How the default is written in .env.example."""
        if self.example is not None:
            return self.example
        d = self.default
        if d is None or self.kind == "secret":
            return ""
        if isinstance(d, bool):
            return "true" if d else "false"
        if isinstance(d, (list, tuple)) and self.kind == "list":
            return ",".join(map(str, d))
        if isinstance(d, tuple):
            return "-".join(map(str, d))
        if isinstance(d, dt.time):
            return f"{d:%H:%M}"
        if isinstance(d, float) and d.is_integer():
            return str(int(d))
        return str(d)


@dataclass
class Group:
    """A titled block of settings in .env.example."""
    title: str
    options: list[Opt]
    about: str = ""


# ---- settings the whole hub uses --------------------------------------------------------------
CORE: list[Group] = [
    Group("Board connection", [
        Opt("driver", "virtual", "Which driver writes to the board: local | cloud | virtual. Virtual prints "
            "the board to the log; use it until your board arrives.", choices=("local", "cloud", "virtual")),
        Opt("fallback", "", "Optional fallback driver if the primary write fails (e.g. cloud)",
            choices=("", "local", "cloud", "virtual")),
        Opt("local_host", "", "Local API (preferred): the board's IP address or hostname"),
        Opt("local_api_key", None, "Get it once with: vb enable --host <board-ip> --token <enablement-token>",
            kind="secret"),
        Opt("rw_key", None, "Cloud Read/Write API key (only for the cloud driver or fallback)", kind="secret"),
    ]),
    Group("Remote access (Cloudflare Tunnel + Access; see docs/cloudflare.md)", [
        Opt("cf_team_domain", "", "Your Cloudflare Zero Trust team domain"),
        Opt("cf_aud", None, "AUD tag of the family app", kind="secret"),
        Opt("cf_health_aud", None, "AUD tag of the second Access app that lets phones send Apple Health "
            "data (docs/health.md)", kind="secret"),
        Opt("family_file", "family.json", "Who can sign in, their roles (admin | poster), colors, and posting limits"),
    ]),
    Group("Hub server", [
        Opt("host", "0.0.0.0", "Listens on all interfaces so family phones on Wi-Fi can reach it"),  # nosec B104
        Opt("port", 8080, "", low=1, high=65535),
        Opt("token", None, "Shared secret for clients on your network (panel, CLI, Home Assistant). install.sh "
            "fills it in. Leaving it blank lets anyone on your Wi-Fi control the board.", kind="secret"),
        Opt("allowed_hosts", [], "Extra host names allowed for local requests (DNS-rebinding protection). "
            "IPs, localhost and *.local names are always allowed."),
        Opt("min_interval", 15.0, "Minimum seconds between board writes; the flaps need time to settle", low=1),
        Opt("default_hold", 1800.0, "How long a manual message stays up before the rotation can replace it (seconds)",
            low=0),
        Opt("db_path", "vbhub.db", "The hub's database: history and what each source has shown"),
        Opt("history_days", 90, "Days of board history to keep (0 = forever)", low=0),
        Opt("tz", "America/Chicago", "Time zone for calendars, countdowns and quiet hours"),
        Opt("heart_board", False, "Newer boards show a heart where older ones show °. If yours does, set true: "
            "° is dropped from text (28° -> 28) and {heart} gives you the heart."),
        Opt("board_color", "white", "The color of your board. On a white board, white and black tiles swap so "
            "stripes, checkerboards and borders stay visible.", choices=("white", "black")),
        Opt("transitions", True, "Animated transitions (board firmware v4.0+); false = always classic. Falls back "
            "if the board doesn't support them"),
        Opt("transition", "classic", "How the board changes for everyday messages, as in the Vestaboard app: "
            "classic, wave (left to right), drift (right to left), curtain (outside in), or row, diagonal. The "
            "app's own setting doesn't reach the hub's messages, so set it here.",
            choices=("classic", "wave", "drift", "curtain", "row", "diagonal")),
        Opt("transition_speed", "gentle", "gentle (quieter: each column settles first) or fast", choices=("gentle", "fast")),
        Opt("transition_for", [], "A different transition for some sources, e.g. family=curtain,weather=classic,"
            "cli=wave (source names as in the control panel's history: family, web, cli, a plugin name...)"),
        Opt("transition_step_ms", 0, "Milliseconds between steps, to fine-tune the speed (0 = use the speed above)",
            low=0, advanced=True),
        Opt("animations", True, "Multi-frame animations for big moments (slot machine, confetti, fireworks...). "
            "Local connection only."),
        Opt("animation_gap", 2.5, "Seconds between animation frames. Raise it if frames blur together.", low=0),
        Opt("animate", [], "Change or turn off one source's animation, e.g. news=off,smoker=confetti"),
        Opt("plugins", [], "Content sources to run, comma-separated (each is described below; gas, tours, movies "
            "and flights also need a free key; homeassistant needs your Home Assistant)",
            example="morning,weather,calendar,countdown,facts,health,nfl,mlb,stocks,smoker,trip,occasions,quote,"
                    "onthisday,nws,aurora,word,trivia,sky,art,birthdays,birthdays_next,forecast,news,skywatch,"
                    "metronorth,teams,playoffs,air,lake,snowfall,quakes,releases,dadjoke,planes,goodnews,science"),
    ]),
    Group("Quiet hours", [
        Opt("quiet_hours", "22:00-07:00", "When the board stays still. Blank turns quiet hours off.", blank="",
            kind="window"),
        Opt("quiet_settle", "calendar", "What the board shows as quiet hours begin: calendar | blank | none | "
            "text:GOOD NIGHT"),
        Opt("quiet_allow", ["cli", "web", "plugin:nfl"], "Sources allowed through during quiet hours (prefix "
            "match). Urgent messages always get through."),
        Opt("quiet_min_priority", 100, "Anything at or above this priority gets through quiet hours"),
    ]),
    Group("Rotation", [
        Opt("rotation_file", "rotation.json", "Time-of-day playlists (optional; sensible defaults are built in)"),
    ]),
    Group("Monitoring", [
        Opt("notify_ntfy", "", "Phone alerts via the ntfy app: https://ntfy.sh/<a long, unguessable topic>"),
        Opt("notify_webhook", "", "Or a webhook that gets {title, message} (e.g. a Home Assistant automation)"),
        Opt("alert_after_failures", 3, "Alert after this many failures in a row", low=1),
        Opt("monitor_interval", 300.0, "Seconds between board checks", low=10),
    ]),
    Group("Updates", [
        Opt("update_trust", [], "update.sh refuses new commits whose author email isn't listed here "
            "(comma-separated). Your GitHub commit email is on github.com/settings/emails."),
    ]),
    Group("Backups", [
        Opt("backup_dir", "backups", ""),
        Opt("backup_keep", 30, "Local copies on the Pi: how many of the newest to keep (0 = keep forever)", low=0),
        Opt("backup_remote", "", "Off-Pi copies, encrypted (scripts/setup-gdrive.sh; docs/backups.md). "
            "Blank = local only."),
        Opt("backup_remote_keep_days", 0, "0 = keep every copy on Google Drive forever; or days to keep", low=0),
        Opt("rclone", "rclone", "The rclone command backups upload with", advanced=True),
    ]),
    Group("Home location (weather, sun and moon, air quality, planes...)", [
        Opt("weather_lat", None, "Latitude of home", kind="float", example="44.9778", low=-90, high=90),
        Opt("weather_lon", None, "Longitude of home", kind="float", example="-93.2650", low=-180, high=180),
        Opt("weather_label", "HOME", "What the board calls home", example="Minneapolis"),
        Opt("weather_units", "fahrenheit", "", choices=("fahrenheit", "celsius")),
        Opt("weather_places", "", "More places that take turns with home on the weather screen: "
            "name|latitude|longitude, ';' between them", example="Duluth|46.7867|-92.1005"),
        Opt("weather_trip_days", 7, "Places you're traveling to (from the family calendar) show from this "
            "many days before the trip", low=0),
    ]),
    Group("Calendar (shared by calendar, countdowns, occasions, birthdays and trip)", [
        Opt("calendar_ics_urls", [], "The family calendar's secret address in iCal format (comma-separate "
            "several). Treat it like a password."),
        Opt("calendar_hide_tag", "#private", "Events with this tag never show"),
    ]),
    Group("CLI (client side; also works on your Mac)", [
        Opt("url", "http://localhost:8080", "Where the vb command finds the hub"),
    ]),
]

# Every plugin also takes these (VBHUB_<PLUGIN>_INTERVAL and so on); listed once, not per plugin.
PER_PLUGIN = ("interval", "event_priority", "hold")

_registry: dict[str, Opt] | None = None


def registry() -> dict[str, Opt]:
    """Every declared setting by name: the core ones and every registered plugin's."""
    global _registry
    if _registry is None:
        from .plugins import REGISTRY
        found: dict[str, Opt] = dict(CORE_BY_NAME)
        for cls in REGISTRY.values():
            for o in getattr(cls, "options", ()):
                if o.name in found and found[o.name] is not o:
                    raise RuntimeError(f"setting {o.name} declared twice")
                o.group = o.group or cls.name
                found[o.name] = o
        _registry = found
    return _registry


def _core() -> dict[str, Opt]:
    out = {}
    for g in CORE:
        for o in g.options:
            o.group = g.title
            out[o.name] = o
    return out


CORE_BY_NAME = _core()


def find(name: str) -> Opt:
    name = name.lower()
    if name in CORE_BY_NAME:                  # without loading every plugin (the CLI, backups)
        return CORE_BY_NAME[name]
    try:
        return registry()[name]
    except KeyError:
        pass
    plugin, _, what = name.rpartition("_")
    if what in PER_PLUGIN and plugin:
        return Opt(name, None, kind="str")     # parsed by the plugin base class
    raise KeyError(f"setting {name!r} isn't declared; add an Opt for it")


def get(name: str):
    return find(name).parse(os.environ.get(f"VBHUB_{name.upper()}"))


def problems(names: list[str] | None = None) -> list[str]:
    """Every declared setting that's set to something unusable (all of them, or just `names`)."""
    out = []
    for o in registry().values():
        if names is not None and o.name not in names:
            continue
        try:
            o.parse(os.environ.get(o.env))
        except SettingError as e:
            out.append(str(e))
    return out
