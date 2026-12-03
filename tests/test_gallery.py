import asyncio

from vbhub.config import Settings
from vbhub.plugins.art import ArtPlugin
from vbhub.render import grid_to_text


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
    first = asyncio.run(a.build())
    cap = a.follow_up()
    assert "PIET MONDRIAN, 1930" in grid_to_text(cap) and a.follow_up() is None   # handed over once
    asyncio.run(a.build())                                          # a pattern: no caption
    assert a.follow_up() is None
    asyncio.run(a.build())
    assert "MALEVICH" in grid_to_text(a.follow_up())
    assert first[4][0] == 70 or first[4][0] == 0                  # Mondrian's black line, either board
    monkeypatch.setenv("VBHUB_ART_MODE", "patterns")
    p = ArtPlugin(Settings(), None)
    asyncio.run(p.build())
    assert p.follow_up() is None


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
