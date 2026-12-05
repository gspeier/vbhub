"""Gas prices: the weekly average for regular, from the US Energy Information Administration.

  {yellow} GAS  REGULAR  NOV 30
  MINNESOTA     $3.25 -4C
  MIDWEST       $3.19 -2C
  US AVERAGE    $3.51 +1C

Published every Monday. Needs a free key from https://www.eia.gov/opendata/register.php
"""
from __future__ import annotations

import datetime as dt

from ..fmt import month_day
from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin

URL = "https://api.eia.gov/v2/seriesid/PET.EMM_EPMR_PTE_{}_DPG.W"


def parse_areas(spec: str) -> list[tuple[str, str]]:
    out = []
    for part in spec.split(","):
        code, _, label = part.partition(":")
        if code.strip():
            out.append((code.strip().upper(), (label.strip() or code.strip()).upper()))
    return out


def latest_two(data: dict) -> tuple[str, float, float | None] | None:
    rows = []
    for r in (data.get("response") or {}).get("data") or []:
        try:
            rows.append((str(r["period"]), float(r["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return None
    rows.sort(reverse=True)
    return rows[0][0], rows[0][1], rows[1][1] if len(rows) > 1 else None


def gas_grid(rows: list[tuple[str, float, float | None]], period: str):
    d = dt.date.fromisoformat(period[:10])
    lines = [lr("{yellow} GAS  REGULAR", month_day(d))]
    for label, price, prev in rows[:5]:
        change = ""
        if prev is not None:
            cents = round((price - prev) * 100)
            change = f" {'+' if cents > 0 else '-' if cents < 0 else ''}{abs(cents)}C" if cents else " SAME"
        lines.append(lr(label[:12], f"${price:.2f}{change}"))
    return render_lines(lines, align="left").grid


class GasPlugin(Plugin):
    name = "gas"
    title = "Gas prices"
    about = "Gas prices (free key: eia.gov/opendata/register.php)"
    options = [
        Opt("eia_key", None, "", kind="secret"),
        Opt("gas_areas", "R20:MIDWEST,NUS:US AVERAGE", "code:label, comma-separated. Codes: NUS (US), R10-R50 "
            "(regions; R20 Midwest), SCA SCO SFL SMA SMN SNY SOH STX SWA (states), YBOS YORD YCLE YDEN Y44HO "
            "Y05LA YMIA Y35NY Y05SF Y48SE (cities)", example="SMN:MINNESOTA,R20:MIDWEST,NUS:US AVERAGE"),
    ]

    async def build(self):
        key = self.get("eia_key")
        if not key:
            raise ValueError("set VBHUB_EIA_KEY (free from eia.gov/opendata)")
        areas = parse_areas(self.get("gas_areas"))
        rows, period = [], None
        for code, label in areas:
            got = latest_two(await self.fetch_json(URL.format(code), {"api_key": key}, ttl=6 * 3600))
            if got:
                period = max(period or got[0], got[0])
                rows.append((label, got[1], got[2]))
        return gas_grid(rows, period) if rows else None
