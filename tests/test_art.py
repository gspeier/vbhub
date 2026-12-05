"""Art: seasonal patterns, paintings and captions."""
import asyncio
import datetime as dt

from vbhub import charset
from vbhub.config import Settings
from vbhub.plugins.base import Screens
from vbhub.plugins.art import PALETTES, ArtPlugin, art_grid, lit, theme_for
from vbhub.render import grid_to_text


# ---------------------------------------------------------------------- art -----
def test_art_follows_the_season_and_never_goes_flat():
    assert theme_for(dt.date(2026, 12, 3)) == "christmas" and theme_for(dt.date(2026, 12, 30)) == "newyear"
    assert theme_for(dt.date(2027, 1, 20)) == "winter" and theme_for(dt.date(2026, 7, 4)) == "july4"
    assert theme_for(dt.date(2026, 10, 25)) == "halloween" and theme_for(dt.date(2026, 4, 10)) == "spring"
    for theme in PALETTES:
        for seed in range(30):
            g = art_grid(theme, seed)
            assert len(g) == 6 and all(len(r) == 22 for r in g) and len({c for r in g for c in r}) > 1
    charset.configure(white_board=True)
    try:
        assert lit("white") == 0 and lit("black") == 70
    finally:
        charset.configure()
    a = ArtPlugin(Settings(), None)
    assert asyncio.run(a.build()) != asyncio.run(a.build())                    # a new pattern each time


def test_gallery_paintings_and_captions():
    from vbhub.plugins.art import caption_grid, painting_grid
    from vbhub.plugins.gallery import GALLERY
    from vbhub.render import render_text
    for work in GALLERY:
        g = painting_grid(work)
        assert len(g) == 6 and all(len(r) == 22 for r in g)
        text = f"{work['title']}\n{work['artist']}, {work['year']}\n{work['fact']}"
        r = render_text(text, rows=6)
        assert not r.overflow and not r.warnings, work["title"]     # caption fits, every character exists
        assert work["artist"] in grid_to_text(caption_grid(work))


def test_art_alternates_paintings_with_patterns_and_caption_follows(monkeypatch):
    a = ArtPlugin(Settings(), None)
    first, cap = asyncio.run(a.build())                             # the painting, then its caption
    assert "PIET MONDRIAN, 1930" in grid_to_text(cap)
    assert not isinstance(asyncio.run(a.build()), Screens)         # a pattern: no caption
    _, cap = asyncio.run(a.build())
    assert "MALEVICH" in grid_to_text(cap)
    assert first[4][0] == 70 or first[4][0] == 0                  # Mondrian's black line, either board
    monkeypatch.setenv("VBHUB_ART_MODE", "patterns")
    p = ArtPlugin(Settings(), None)
    assert not isinstance(asyncio.run(p.build()), Screens)


def test_rotation_shows_the_caption_next():
    from vbhub.rotation import Rotator

    class Sched:
        current = None

        def __init__(self):
            self.shown = []

        def submit(self, m):
            self.shown.append(grid_to_text(m.grid))

    class Other:
        rotation = True
        name = "facts"

        async def build(self):
            return "A FUN FACT"

    art, s = ArtPlugin(Settings(), None), Sched()
    r = Rotator(Settings(tz="America/Chicago"), s, {"art": art, "facts": Other()})
    r.config = {"blocks": [], "default": ["art", "facts"]}
    for _ in range(3):
        asyncio.run(r.step())
    assert "MONDRIAN" not in s.shown[0] and "PIET MONDRIAN" in s.shown[1] and "A FUN FACT" in s.shown[2]
