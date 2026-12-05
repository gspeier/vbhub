"""Movies opening this week, from The Movie Database (TMDB).

  {red} OPENING FRI DEC 4
  (this week's biggest release)
  (the next one)
  ...

The week's wide releases by popularity, then (on alternate turns) the most popular films still in
theaters. Needs a free key: https://www.themoviedb.org/settings/api (the API key or the longer
read access token both work).
"""
from __future__ import annotations

import datetime as dt

from ..fmt import weekday_month_day
from ..options import Opt
from ..render import render_lines
from .base import Plugin

API = "https://api.themoviedb.org/3/movie/"


def opening(results: list[dict], today: dt.date) -> tuple[dt.date | None, list[str]]:
    """Titles released from three days ago to six days ahead, most popular first."""
    picks = []
    for m in results:
        try:
            d = dt.date.fromisoformat(str(m.get("release_date") or ""))
        except ValueError:
            continue
        if today - dt.timedelta(days=3) <= d <= today + dt.timedelta(days=6):
            picks.append((float(m.get("popularity") or 0), d, str(m.get("title") or "").upper()))
    picks.sort(reverse=True)
    if not picks:
        return None, []
    day = max((d for _, d, _ in picks[:5]), key=lambda d: sum(1 for _, x, _ in picks[:5] if x == d))
    return day, [t for _, _, t in picks[:5]]


def clip(title: str, width: int = 22) -> str:
    """Cut a long title at a word, not mid-word."""
    if len(title) <= width:
        return title
    cut = title[:width + 1].rsplit(" ", 1)[0].rstrip(":-,")
    return cut if len(cut) >= 8 else title[:width]


def movies_grid(head: str, titles: list[str]):
    return render_lines(["{red} " + head[:20]] + [clip(t) for t in titles[:5]], align="left").grid


class MoviesPlugin(Plugin):
    name = "movies"
    title = "Movies"
    about = "Movies opening this week (free key or read access token: themoviedb.org/settings/api)"
    options = [
        Opt("tmdb_key", None, "", kind="secret"),
        Opt("movies_region", "US", "Two-letter country code for release dates"),
    ]

    async def _list(self, kind: str) -> list[dict]:
        key = self.get("tmdb_key") or ""
        if not key:
            raise ValueError("set VBHUB_TMDB_KEY (free from themoviedb.org)")
        params = {"region": self.get("movies_region").upper(), "language": "en-US"}
        headers = None
        if len(key) > 40:                                       # a v4 read access token
            headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        else:
            params["api_key"] = key
        data = await self.fetch_json(API + kind, params, ttl=6 * 3600, headers=headers)
        return data.get("results") or []

    async def build(self):
        today = self.today()
        if self.next_turn() % 2 == 0:
            day, titles = opening(await self._list("upcoming") + await self._list("now_playing"), today)
            if titles:
                return movies_grid(f"OPENING {weekday_month_day(day)}", titles)
        playing = sorted(await self._list("now_playing"), key=lambda m: -float(m.get("popularity") or 0))
        titles = [str(m.get("title") or "").upper() for m in playing[:5]]
        return movies_grid("NOW PLAYING", titles) if titles else None
