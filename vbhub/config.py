"""Settings from environment variables (and an optional .env file). What each one means, its type and
its default are declared in options.py (the hub's own) and in each plugin's `options`."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from . import options
from .options import SettingError

log = logging.getLogger("vbhub.config")


@dataclass
class Settings:
    driver: str = "virtual"
    fallback: str | None = None
    local_host: str | None = None
    local_api_key: str | None = None
    rw_key: str | None = None
    # Listens on all interfaces so family phones on Wi-Fi can reach it; guarded by token + host checks.
    host: str = "0.0.0.0"  # nosec B104
    port: int = 8080
    token: str | None = None
    min_interval: float = 15.0
    default_hold: float = 1800.0
    db_path: str = "vbhub.db"
    plugins: list[str] = field(default_factory=list)
    tz: str = "America/Chicago"
    heart_board: bool = False
    board_color: str = "white"          # white | black: the color of your board's tiles
    problems: list[str] = field(default_factory=list)   # settings that couldn't be read (defaults used)

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> "Settings":
        if env_file:
            load_dotenv(env_file, override=False)
        problems: list[str] = []

        def v(name):
            try:
                return options.get(name)
            except SettingError as e:          # a typo here shouldn't stop the hub: use the default, say so
                problems.append(f"{e} (using {options.find(name).shown() or 'the default'})")
                log.error("%s", problems[-1])
                return options.find(name).default
        return cls(
            driver=v("driver"), fallback=v("fallback") or None, local_host=v("local_host") or None,
            local_api_key=v("local_api_key") or None, rw_key=v("rw_key") or None,
            host=v("host"), port=v("port"), token=v("token") or None,
            min_interval=v("min_interval"), default_hold=v("default_hold"), db_path=v("db_path"),
            plugins=[p.lower() for p in v("plugins")], tz=v("tz"), heart_board=v("heart_board"),
            board_color=v("board_color"), problems=problems,
        )

    @property
    def zone(self):
        from zoneinfo import ZoneInfo
        return ZoneInfo(self.tz)

    @staticmethod
    def raw(name: str) -> str | None:
        """The setting exactly as written (None when unset or blank), for the few read by pattern."""
        v = os.environ.get(f"VBHUB_{name.upper()}")
        return v if v and v.strip() else None

    @staticmethod
    def get(name: str):
        """A declared setting, converted to its type. Raises SettingError naming a bad value."""
        return options.get(name)
