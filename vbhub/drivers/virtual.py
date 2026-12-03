"""A fake board for development: keeps the grid in memory and logs a preview."""
from __future__ import annotations

import logging

from ..render import Grid, blank_grid, to_ascii

log = logging.getLogger("vbhub.virtual")


class VirtualDriver:
    name = "virtual"
    animates = True

    def __init__(self, echo: bool = True):
        self.grid: Grid = blank_grid()
        self.writes: list[Grid] = []
        self.transitions: list[dict | None] = []
        self.echo = echo

    async def write(self, grid: Grid, transition: dict | None = None) -> None:
        self.grid = [list(r) for r in grid]
        self.writes.append(self.grid)
        self.transitions.append(transition)
        if self.echo:
            log.info("virtual board updated%s:\n%s", f" ({transition['strategy']})" if transition else "", to_ascii(grid))

    async def read(self) -> Grid | None:
        return self.grid
