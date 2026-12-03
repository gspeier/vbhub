"""Vestaboard cloud Read/Write API (goes via the internet). Useful as a fallback."""
from __future__ import annotations

import json

import httpx

from ..render import Grid

RW_URL = "https://rw.vestaboard.com/"


class CloudDriver:
    name = "cloud"
    animates = False       # one message per 15 seconds: no room for animation frames

    def __init__(self, rw_key: str, timeout: float = 15.0):
        if not rw_key:
            raise ValueError("cloud driver needs VBHUB_RW_KEY")
        self.headers = {"X-Vestaboard-Read-Write-Key": rw_key}
        self.timeout = timeout

    async def write(self, grid: Grid, transition: dict | None = None) -> None:  # transitions ignored
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(RW_URL, headers=self.headers, json=grid)
            r.raise_for_status()

    async def read(self) -> Grid | None:
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.get(RW_URL, headers=self.headers)
            r.raise_for_status()
            data = r.json()
        layout = (data.get("currentMessage") or {}).get("layout") if isinstance(data, dict) else None
        if isinstance(layout, str):
            layout = json.loads(layout)
        return layout if isinstance(layout, list) else None
