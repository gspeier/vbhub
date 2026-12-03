"""Vestaboard Local API: talks to the board directly on your LAN (port 7000)."""
from __future__ import annotations

import json
import logging

import httpx

from ..render import Grid

log = logging.getLogger("vbhub.local")


def _base(host: str) -> str:
    host = host.removeprefix("http://").rstrip("/")
    return f"http://{host}" if ":" in host else f"http://{host}:7000"


class LocalDriver:
    name = "local"
    animates = True        # on the LAN: frames can follow each other quickly

    def __init__(self, host: str, api_key: str, timeout: float = 10.0):
        if not host or not api_key:
            raise ValueError("local driver needs VBHUB_LOCAL_HOST and VBHUB_LOCAL_API_KEY")
        self.url = f"{_base(host)}/local-api/message"
        self.headers = {"X-Vestaboard-Local-Api-Key": api_key}
        self.timeout = timeout
        self.transitions_ok = True

    async def write(self, grid: Grid, transition: dict | None = None) -> None:
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            if transition and self.transitions_ok:
                # Transitions need board firmware v4.0+. If the board rejects the extended
                # payload, stop trying and send plain layouts from then on.
                r = await c.post(self.url, headers=self.headers, json={"characters": grid, **transition})
                if r.status_code < 400:
                    return
                if r.status_code < 500:
                    log.warning("board rejected transition payload (HTTP %s); disabling transitions", r.status_code)
                    self.transitions_ok = False
                else:
                    r.raise_for_status()
            r = await c.post(self.url, headers=self.headers, json=grid)
            r.raise_for_status()

    async def read(self) -> Grid | None:
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.get(self.url, headers=self.headers)
            r.raise_for_status()
            data = r.json()
        if isinstance(data, dict):
            data = data.get("message", data)
        if isinstance(data, str):
            data = json.loads(data)
        return data if isinstance(data, list) else None


async def enable_local_api(host: str, enablement_token: str, timeout: float = 15.0) -> str:
    """One-time exchange of the enablement token (from Vestaboard) for a local API key."""
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(f"{_base(host)}/local-api/enablement",
                         headers={"X-Vestaboard-Local-Api-Enablement-Token": enablement_token})
        r.raise_for_status()
        data = r.json()
    key = data.get("apiKey") if isinstance(data, dict) else None
    if not key:
        raise RuntimeError(f"unexpected response from board: {data!r}")
    return key
