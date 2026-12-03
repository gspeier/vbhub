"""Stock quotes from Finnhub (free API key at finnhub.io; quotes are real-time-ish for US stocks).

VBHUB_FINNHUB_KEY=...            required
VBHUB_STOCKS_SYMBOLS=SPY,QQQ,DIA up to 5
VBHUB_STOCKS_WEEKENDS=false      skip the stocks screen on weekends
VBHUB_PORTFOLIO=AAPL:50,MSFT:20  your holdings as SYMBOL:shares (optional, up to 20). Adds a
                                 "my portfolio" screen with today's change as a percentage and
                                 your best and worst movers, plus pages of your holdings' prices.
                                 Share counts stay in .env; the board never shows dollar amounts.

Screens take turns, one per rotation slot: markets, portfolio, holdings 1, holdings 2, ...
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from ..render import lr, render_lines
from .base import Plugin

URL = "https://finnhub.io/api/v1/quote"
NY = ZoneInfo("America/New_York")


def market_state(now: dt.datetime, last_trade: dt.datetime | None = None) -> str:
    ny = now.astimezone(NY)
    if ny.weekday() >= 5:
        return "CLOSED"
    t = ny.time()
    if t < dt.time(9, 30):
        return "PRE-MKT"
    if t >= dt.time(16, 0):
        return "CLOSED"
    if last_trade and now - last_trade > dt.timedelta(minutes=30):
        return "CLOSED"   # market holiday
    return "OPEN"


def fmt_price(p: float) -> str:
    return f"{p:,.0f}" if p >= 1000 else f"{p:,.2f}"


def quote_row(sym: str, price: float, pct: float) -> str:
    tile = "{green}" if pct > 0.05 else "{red}" if pct < -0.05 else "{white}"
    return lr(sym, f"{fmt_price(price)} {tile}{pct:+.1f}%")


def parse_portfolio(raw: str, limit: int = 20) -> dict[str, float]:
    """'AAPL:50, msft:20.5' -> {'AAPL': 50.0, 'MSFT': 20.5}; bad entries are skipped."""
    out: dict[str, float] = {}
    for part in str(raw or "").split(","):
        sym, _, qty = part.strip().partition(":")
        try:
            n = float(qty)
        except ValueError:
            continue
        if sym.strip() and n > 0:
            out[sym.strip().upper()] = out.get(sym.strip().upper(), 0) + n
    return dict(list(out.items())[:limit])


def portfolio_change(holdings: dict[str, float], quotes: dict[str, dict]) -> float | None:
    """Today's change of the whole portfolio in percent, weighted by value (no dollars leave here)."""
    before = sum(n * float(quotes[s].get("pc") or 0) for s, n in holdings.items() if s in quotes)
    now = sum(n * float(quotes[s].get("c") or 0) for s, n in holdings.items() if s in quotes)
    return (now - before) / before * 100 if before else None


def _tile(pct: float) -> str:
    return "{green}" if pct > 0.05 else "{red}" if pct < -0.05 else "{white}"


def portfolio_grid(pct: float, moves: list[tuple[str, float]], state: str):
    up = sum(1 for _, d in moves if d > 0.05)
    down = sum(1 for _, d in moves if d < -0.05)
    ranked = sorted(moves, key=lambda m: m[1], reverse=True)
    rows = [lr("{violet} MY PORTFOLIO", state), lr("TODAY", f"{_tile(pct)} {pct:+.2f}%"),
            lr(f"{up} UP", f"{down} DOWN")]
    if ranked:
        rows.append(lr(f"BEST  {ranked[0][0]}", f"{ranked[0][1]:+.1f}%"))
    if len(ranked) > 1:
        rows.append(lr(f"WORST {ranked[-1][0]}", f"{ranked[-1][1]:+.1f}%"))
    return render_lines(rows, align="left").grid


class StocksPlugin(Plugin):
    name = "stocks"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._i = 0

    def _now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)

    async def _quotes(self, symbols: list[str], key: str, ttl: float) -> tuple[dict[str, dict], dt.datetime | None]:
        quotes, newest = {}, None
        for sym in symbols:
            q = await self.fetch_json(URL, {"symbol": sym, "token": key}, ttl=ttl)
            if not q or not q.get("c"):
                continue
            quotes[sym] = q
            if q.get("t"):
                ts = dt.datetime.fromtimestamp(int(q["t"]), dt.timezone.utc)
                newest = max(newest, ts) if newest else ts
        return quotes, newest

    async def build(self):
        key = self.settings.opt("finnhub_key")
        if not key:
            raise ValueError("set VBHUB_FINNHUB_KEY (free at finnhub.io)")
        now = self._now()
        if now.astimezone(NY).weekday() >= 5 and not self.settings.opt_bool("stocks_weekends", False):
            return None
        symbols = [s.strip().upper() for s in str(self.settings.opt("stocks_symbols", "SPY,QQQ,DIA")).split(",") if s.strip()][:5]
        holdings = parse_portfolio(str(self.settings.opt("portfolio", "")))
        ttl = 60 if market_state(now) == "OPEN" else 1800
        quotes, newest = await self._quotes(list(dict.fromkeys(symbols + list(holdings))), key, ttl)
        state = market_state(now, newest)

        held = [s for s in holdings if s in quotes]
        pages = [held[i:i + 5] for i in range(0, len(held), 5)]
        screens = ["markets"] + (["portfolio"] if held else []) + [f"page{i}" for i in range(len(pages))]
        screen = screens[self._i % len(screens)]
        self._i += 1

        if screen == "portfolio":
            pct = portfolio_change(holdings, quotes)
            if pct is not None:
                return portfolio_grid(pct, [(s, float(quotes[s].get("dp") or 0)) for s in held], state)
            screen = "markets"
        if screen.startswith("page"):
            i = int(screen[4:])
            head = lr(f"{{violet}} HOLDINGS {i + 1}/{len(pages)}" if len(pages) > 1 else "{violet} HOLDINGS", state)
            rows = [quote_row(s, float(quotes[s]["c"]), float(quotes[s].get("dp") or 0)) for s in pages[i]]
            return render_lines([head] + rows, align="left").grid
        rows = [quote_row(s, float(quotes[s]["c"]), float(quotes[s].get("dp") or 0)) for s in symbols if s in quotes]
        if not rows:
            return None
        return render_lines([lr("{green} MARKETS", state)] + rows, align="left").grid
