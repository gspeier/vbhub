from __future__ import annotations

from ..config import Settings
from .base import Driver, FallbackDriver
from .cloud import CloudDriver
from .local import LocalDriver, enable_local_api
from .virtual import VirtualDriver

__all__ = ["Driver", "build_driver", "enable_local_api", "LocalDriver", "CloudDriver", "VirtualDriver"]


def _one(kind: str, s: Settings) -> Driver:
    if kind == "local":
        return LocalDriver(s.local_host or "", s.local_api_key or "")
    if kind == "cloud":
        return CloudDriver(s.rw_key or "")
    if kind == "virtual":
        return VirtualDriver()
    raise ValueError(f"unknown driver {kind!r} (use local, cloud or virtual)")


def build_driver(s: Settings) -> Driver:
    primary = _one(s.driver, s)
    if s.fallback and s.fallback != s.driver:
        return FallbackDriver(primary, _one(s.fallback, s))
    return primary
