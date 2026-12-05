"""Markets and portfolio."""
import asyncio
import datetime as dt

import pytest

from vbhub.config import Settings
from vbhub.plugins.stocks import (
    StocksPlugin,
    market_state,
    parse_portfolio,
    portfolio_change,
    quote_row,
)
from vbhub.render import render_lines, to_ascii

UTC = dt.timezone.utc


HOLDINGS = "AAPL:50,MSFT:20,NVDA:30,AMZN:15,GOOGL:25,META:10,TSLA:8,JPM:40,V:12,COST:5"


QUOTES = {"SPY": (598.12, 595.0), "QQQ": (510.0, 512.0), "DIA": (440.0, 439.0),
          "AAPL": (230.0, 228.0), "MSFT": (420.0, 421.0), "NVDA": (140.0, 135.0), "AMZN": (210.0, 209.0),
          "GOOGL": (175.0, 176.0), "META": (590.0, 585.0), "TSLA": (340.0, 352.0), "JPM": (245.0, 244.0),
          "V": (310.0, 310.0), "COST": (920.0, 915.0)}


class FakeStocks(StocksPlugin):
    def __init__(self, monkeypatch, portfolio=HOLDINGS):
        monkeypatch.setenv("VBHUB_FINNHUB_KEY", "k")
        monkeypatch.setenv("VBHUB_PORTFOLIO", portfolio)
        super().__init__(Settings(), None)
        self.calls = []

    def now(self):
        return dt.datetime(2026, 12, 1, 16, tzinfo=UTC)                 # Tuesday, market open

    async def fetch_json(self, url, params=None, ttl=0, headers=None):
        self.calls.append(params["symbol"])
        c, pc = QUOTES[params["symbol"]]
        return {"c": c, "pc": pc, "dp": (c - pc) / pc * 100, "t": 1764604800}


# ---------------------------------------------------------------- stocks ----
def test_stock_rows_and_market_state():
    assert market_state(dt.datetime(2026, 12, 1, 15, tzinfo=UTC)) == "OPEN"          # 10am ET Tue
    assert market_state(dt.datetime(2026, 12, 1, 13, tzinfo=UTC)) == "PRE-MKT"
    assert market_state(dt.datetime(2026, 12, 5, 15, tzinfo=UTC)) == "CLOSED"        # Saturday
    row = to_ascii(render_lines([quote_row("SPY", 598.12, 0.84)]).grid).splitlines()[3]
    assert row.startswith("|SPY") and row.endswith("598.12 █+0.8%|")
    assert "12,346" in quote_row("BRK", 12345.6, -1.2)


def test_stocks_needs_key():
    p = StocksPlugin(Settings(), None)
    try:
        asyncio.run(p.build())
        assert False
    except ValueError as e:
        assert "FINNHUB" in str(e)


def test_parse_portfolio():
    assert parse_portfolio("aapl:50, MSFT:20.5,bad,X:0,Y:-3, AAPL:5") == {"AAPL": 55.0, "MSFT": 20.5}
    assert len(parse_portfolio(HOLDINGS)) == 10


def test_portfolio_change_is_value_weighted():
    q = {"A": {"c": 110, "pc": 100}, "B": {"c": 90, "pc": 100}}
    assert portfolio_change({"A": 3, "B": 1}, q) == pytest.approx(5.0)   # +30 -10 on 400


def test_portfolio_screens_rotate_and_show_no_dollars(monkeypatch):
    p = FakeStocks(monkeypatch)
    assert "MARKETS" in to_ascii(asyncio.run(p.build()))
    screens = [to_ascii(s) for s in asyncio.run(p.build())]          # the portfolio and its pages, back to back
    port = screens[0]
    assert "MY PORTFOLIO" in port and "TODAY" in port and "BEST  NVDA" in port and "WORST TSLA" in port
    assert "$" not in port and "16," not in port and "11," not in port     # percentages only, never balances
    assert "HOLDINGS 1/2" in screens[1] and "AAPL" in screens[1] and "HOLDINGS 2/2" in screens[2] and "COST" in screens[2]
    assert "MARKETS" in to_ascii(asyncio.run(p.build()))
    assert len(set(p.calls)) == 13                                     # each symbol fetched, SPY etc. included


def test_no_portfolio_means_markets_only(monkeypatch):
    p = FakeStocks(monkeypatch, portfolio="")
    assert all("MARKETS" in to_ascii(asyncio.run(p.build())) for _ in range(3))
