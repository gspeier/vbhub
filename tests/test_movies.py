"""Movies opening this week."""
import datetime as dt

from vbhub.plugins.movies import movies_grid, opening
from vbhub.render import grid_to_text

TODAY = dt.date(2026, 12, 3)


def test_movies():
    results = [{"title": "Big Movie", "release_date": "2026-12-05", "popularity": 90},
               {"title": "Small Movie", "release_date": "2026-12-05", "popularity": 10},
               {"title": "Old Movie", "release_date": "2026-10-01", "popularity": 99}]
    day, titles = opening(results, TODAY)
    assert day == dt.date(2026, 12, 5) and titles == ["BIG MOVIE", "SMALL MOVIE"]
    assert "OPENING FRI DEC 4" in grid_to_text(movies_grid("OPENING FRI DEC 4", titles))
