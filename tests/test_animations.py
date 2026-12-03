import asyncio

import pytest

from vbhub import animations
from vbhub.charset import COLS, ROWS, VALID_CODES
from vbhub.drivers import VirtualDriver
from vbhub.render import grid_to_text, render_text
from vbhub.scheduler import Message, Scheduler

FINAL = render_text("EAGLES WIN!\n31-17").grid
BEFORE = render_text("SOMETHING ELSE").grid


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setenv("VBHUB_ANIMATION_GAP", "0")
    monkeypatch.delenv("VBHUB_ANIMATIONS", raising=False)


@pytest.mark.parametrize("name", sorted(animations.ANIMATIONS))
def test_every_animation_makes_valid_frames(name):
    frames = animations.frames_for(name, FINAL, BEFORE, seed=1)
    assert 1 <= len(frames) <= animations.MAX_FRAMES
    for f in frames:
        assert len(f) == ROWS and all(len(r) == COLS for r in f)
        assert all(code in VALID_CODES for r in f for code in r)
        assert f != FINAL                                    # each frame is part of the show


def test_slot_machine_locks_left_to_right():
    frames = animations.frames_for("slot_machine", FINAL, seed=2)
    assert [row[:17] for row in frames[-1]] == [row[:17] for row in FINAL]
    assert [row[:6] for row in frames[0]] != [row[:6] for row in FINAL]


def test_dissolve_starts_from_the_old_board_and_skips_when_nothing_changes():
    frames = animations.frames_for("dissolve", FINAL, BEFORE, seed=3)
    changed = sum(a != b for fr, fi in zip(frames[0], FINAL) for a, b in zip(fr, fi))
    assert changed > 0
    assert animations.frames_for("dissolve", FINAL, FINAL) == []


def test_typewriter_reveals_in_reading_order():
    frames = animations.frames_for("typewriter", FINAL)
    assert grid_to_text(frames[0]) == "" and grid_to_text(frames[1]) in "EAGLES WIN!"


def test_off_switch_and_unknown_names(monkeypatch):
    assert animations.frames_for("nope", FINAL) == []
    assert animations.frames_for(None, FINAL) == []
    monkeypatch.setenv("VBHUB_ANIMATIONS", "false")
    assert animations.frames_for("confetti", FINAL) == []


def test_default_moments_and_overrides(monkeypatch):
    from vbhub.render import blank_grid
    m = Message(grid=FINAL, key="news:abc", source="plugin:news")
    assert animations.choose(m) == "typewriter"
    assert animations.choose(Message(grid=FINAL, key="rotation", source="plugin:news")) is None
    party = Message(grid=FINAL, source="plugin:occasions", frames=[(blank_grid(), None)])
    assert animations.choose(party) == "confetti"
    assert animations.choose(Message(grid=FINAL, source="plugin:occasions", key="alert:x")) is None
    assert animations.choose(Message(grid=FINAL, source="plugin:nfl", animation="fireworks")) == "fireworks"
    assert animations.choose(Message(grid=FINAL, source="api", animation="confetti")) == "confetti"
    monkeypatch.setenv("VBHUB_ANIMATE", "news=off, nfl=confetti")
    assert animations.choose(m) is None
    assert animations.choose(Message(grid=FINAL, source="plugin:nfl", animation="fireworks")) == "confetti"
    assert animations.choose(Message(grid=FINAL, source="plugin:nfl")) is None


def _play(driver):
    async def go():
        s = Scheduler(driver, min_interval=0.01)
        task = asyncio.create_task(s.run())
        s.submit(Message(grid=FINAL, priority=90, animation="confetti"))
        await asyncio.sleep(0.2)
        task.cancel()
    asyncio.run(go())
    return driver


def test_scheduler_plays_the_frames_then_the_message():
    d = _play(VirtualDriver(echo=False))
    assert len(d.writes) == 5 and d.writes[-1] == FINAL


def test_cloud_style_connection_skips_straight_to_the_message():
    d = VirtualDriver(echo=False)
    d.animates = False
    _play(d)
    assert d.writes == [FINAL]


def test_api_accepts_an_animation():
    import time

    from fastapi.testclient import TestClient

    from vbhub.api import create_app
    from vbhub.config import Settings
    from vbhub.store import Store
    d = VirtualDriver(echo=False)
    app = create_app(Settings(driver="virtual", min_interval=0.01, plugins=[]), driver=d, store=Store(":memory:"))
    with TestClient(app) as c:
        assert c.post("/message", json={"text": "HI", "animation": "fireworks"}).status_code == 200
        assert c.post("/message", json={"text": "HI", "animation": "spin"}).status_code == 422
        time.sleep(0.3)
    assert len(d.writes) == 5
