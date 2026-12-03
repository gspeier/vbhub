"""Settings from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    driver: str = "virtual"
    fallback: str | None = None
    local_host: str | None = None
    local_api_key: str | None = None
    rw_key: str | None = None
    # Listens on all interfaces so family phones on Wi-Fi can reach it; guarded by token + host checks.
    host: str = "0.0.0.0"
    port: int = 8080
    token: str | None = None
    min_interval: float = 15.0
    default_hold: float = 1800.0
    db_path: str = "vbhub.db"
    plugins: list[str] = field(default_factory=list)
    tz: str = "America/Chicago"
    heart_board: bool = False
    board_color: str = "white"          # white | black: the color of your board's tiles

    @classmethod
    def from_env(cls, env_file: str | None = ".env") -> "Settings":
        if env_file:
            load_dotenv(env_file, override=False)
        e = os.environ.get
        return cls(
            driver=(e("VBHUB_DRIVER") or "virtual").lower(),
            fallback=(e("VBHUB_FALLBACK") or None),
            local_host=e("VBHUB_LOCAL_HOST") or None,
            local_api_key=e("VBHUB_LOCAL_API_KEY") or None,
            rw_key=e("VBHUB_RW_KEY") or None,
            host=e("VBHUB_HOST") or "0.0.0.0",
            port=int(e("VBHUB_PORT") or 8080),
            token=e("VBHUB_TOKEN") or None,
            min_interval=float(e("VBHUB_MIN_INTERVAL") or 15),
            default_hold=float(e("VBHUB_DEFAULT_HOLD") or 1800),
            db_path=e("VBHUB_DB_PATH") or "vbhub.db",
            plugins=[p.strip().lower() for p in (e("VBHUB_PLUGINS") or "").split(",") if p.strip()],
            tz=e("VBHUB_TZ") or "America/Chicago",
            heart_board=_bool(e("VBHUB_HEART_BOARD")),
            board_color="black" if (e("VBHUB_BOARD_COLOR") or "white").strip().lower() == "black" else "white",
        )

    @property
    def zone(self):
        from zoneinfo import ZoneInfo
        return ZoneInfo(self.tz)

    @staticmethod
    def opt(name: str, default=None):
        """Plugin options live in the environment as VBHUB_<NAME>, e.g. VBHUB_WEATHER_LAT."""
        v = os.environ.get(f"VBHUB_{name.upper()}")
        return default if v is None or v == "" else v

    @staticmethod
    def opt_bool(name: str, default: bool = False) -> bool:
        return _bool(os.environ.get(f"VBHUB_{name.upper()}"), default)
