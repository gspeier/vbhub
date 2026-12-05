"""Stock quotes from Finnhub (free API key at finnhub.io; quotes are real-time-ish for US stocks).

Turns alternate between the markets screen and, if you list your holdings, your portfolio: today's
change as a percentage with your best and worst movers, then the pages of your holdings' prices
right after it. Share counts stay in .env; the board never shows dollar amounts.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from ..options import Opt
from ..render import lr, render_lines
from .base import Plugin, Screens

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
    title = "Markets"
    about = "Stocks (free key at finnhub.io)"
    options = [
        Opt("finnhub_key", None, "", kind="secret"),
        Opt("stocks_symbols", ["SPY", "QQQ", "DIA"], "Up to 5 symbols for the markets screen"),
        Opt("stocks_weekends", False, "Show the markets on weekends too"),
        Opt("portfolio", "", "Your holdings, SYMBOL:shares, comma-separated (up to 20), e.g. AAPL:50,MSFT:20. "
            "Adds a \"my portfolio\" screen with today's change as a percentage, best and worst movers, and "
            "pages of your holdings' prices. Never shows dollars."),
    ]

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
        key = self.get("finnhub_key")
        if not key:
            raise ValueError("set VBHUB_FINNHUB_KEY (free at finnhub.io)")
        now = self.now()
        if now.astimezone(NY).weekday() >= 5 and not self.get("stocks_weekends"):
            return None
        symbols = [s.upper() for s in self.get("stocks_symbols")][:5]
        holdings = parse_portfolio(self.get("portfolio"))
        ttl = 60 if market_state(now) == "OPEN" else 1800
        quotes, newest = await self._quotes(list(dict.fromkeys(symbols + list(holdings))), key, ttl)
        state = market_state(now, newest)

        held = [s for s in holdings if s in quotes]
        pct = portfolio_change(holdings, quotes) if held else None
        if pct is not None and self.next_turn() % 2:              # the portfolio, then its pages right after
            pages = [held[i:i + 5] for i in range(0, len(held), 5)]
            out = Screens(portfolio_grid(pct, [(s, float(quotes[s].get("dp") or 0)) for s in held], state))
            for i, page in enumerate(pages):
                head = lr(f"{{violet}} HOLDINGS {i + 1}/{len(pages)}" if len(pages) > 1 else "{violet} HOLDINGS",
                          state)
                rows = [quote_row(s, float(quotes[s]["c"]), float(quotes[s].get("dp") or 0)) for s in page]
                out.append(render_lines([head] + rows, align="left").grid)
            return out
        rows = [quote_row(s, float(quotes[s]["c"]), float(quotes[s].get("dp") or 0)) for s in symbols if s in quotes]
        if not rows:
            return None
        return render_lines([lr("{green} MARKETS", state)] + rows, align="left").grid
