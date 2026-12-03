from __future__ import annotations

import logging
from typing import Protocol

from ..render import Grid

log = logging.getLogger("vbhub.driver")


class Driver(Protocol):
    name: str

    async def write(self, grid: Grid, transition: dict | None = None) -> None: ...
    async def read(self) -> Grid | None: ...


class FallbackDriver:
    """Try the primary driver; if the write fails, use the fallback."""

    def __init__(self, primary: Driver, fallback: Driver):
        self.primary, self.fallback = primary, fallback
        self.name = f"{primary.name}+{fallback.name}"
        self.animates = getattr(primary, "animates", True)

    async def write(self, grid: Grid, transition: dict | None = None) -> None:
        try:
            await self.primary.write(grid, transition)
        except Exception as e:  # noqa: BLE001
            log.warning("primary driver %s failed (%s); using %s", self.primary.name, e, self.fallback.name)
            await self.fallback.write(grid, transition)

    async def read(self) -> Grid | None:
        try:
            return await self.primary.read()
        except Exception:  # noqa: BLE001
            return await self.fallback.read()
