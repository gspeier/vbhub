"""Everyday transitions: the default, per source, per message, and the big moments' own."""
import asyncio
import time

from fastapi.testclient import TestClient

from vbhub import effects
from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.render import render_text
from vbhub.scheduler import Message, Scheduler
from vbhub.store import Store


def sent(*msgs):
    """Write each message through a real scheduler; return what the board was sent."""
    async def go():
        d = VirtualDriver(echo=False)
        s = Scheduler(d, min_interval=0.01)
        task = asyncio.create_task(s.run())
        for m in msgs:
            s.submit(m)
            await asyncio.sleep(0.05)
        task.cancel()
        return d.transitions
    return asyncio.run(go())


def msg(text, **kw):
    return Message(grid=render_text(text).grid, **kw)


def test_classic_by_default_sends_no_transition():
    assert sent(msg("HI", source="cli")) == [None]


def test_default_style_and_speed(monkeypatch):
    monkeypatch.setenv("VBHUB_TRANSITION", "wave")
    assert sent(msg("HI", source="cli")) == [{"strategy": "column", "step_interval_ms": 400}]      # gentle
    monkeypatch.setenv("VBHUB_TRANSITION_SPEED", "fast")
    monkeypatch.setenv("VBHUB_TRANSITION", "curtain")
    assert sent(msg("HI", source="plugin:weather")) == [{"strategy": "edges-to-center", "step_interval_ms": 120}]
    monkeypatch.setenv("VBHUB_TRANSITION_STEP_MS", "250")
    assert sent(msg("HI", source="cli")) == [{"strategy": "edges-to-center", "step_interval_ms": 250}]


def test_per_source(monkeypatch):
    monkeypatch.setenv("VBHUB_TRANSITION", "wave")
    monkeypatch.setenv("VBHUB_TRANSITION_FOR", "family=curtain,family:jane=drift,weather=classic,cli=row")
    strategies = [t and t["strategy"] for t in sent(
        msg("A", source="family:alex"), msg("B", source="family:jane"), msg("C", source="plugin:weather"),
        msg("D", source="cli"), msg("E", source="plugin:facts"))]
    assert strategies == ["edges-to-center", "reverse-column", None, "row", "column"]


def test_big_moments_keep_their_own_and_off_means_off(monkeypatch):
    monkeypatch.setenv("VBHUB_TRANSITION", "drift")
    touchdown = msg("TD", source="plugin:nfl", transition=effects.transition("wave"))
    assert sent(touchdown) == [{"strategy": "column", "step_interval_ms": 60}]
    monkeypatch.setenv("VBHUB_TRANSITIONS", "false")
    assert sent(msg("HI", source="cli"), msg("TD", source="plugin:nfl", transition=effects.transition("wave"))) \
        == [None, None]


def test_per_message_from_the_api(monkeypatch):
    monkeypatch.setenv("VBHUB_TRANSITION", "wave")
    d = VirtualDriver(echo=False)
    app = create_app(Settings(driver="virtual", min_interval=0.01), driver=d, store=Store(":memory:"),
                     background=False)
    with TestClient(app) as c:
        assert c.get("/status").json()["transition"] == {"style": "wave", "speed": "gentle", "on": True}
        c.post("/message", json={"text": "ONE", "transition": "curtain", "transition_speed": "fast"})
        time.sleep(0.1)
        c.post("/message", json={"text": "TWO", "transition": "classic"})
        time.sleep(0.1)
        c.post("/message", json={"text": "THREE"})
        time.sleep(0.1)
        assert c.post("/message", json={"text": "X", "transition": "random"}).status_code == 422
    assert d.transitions == [{"strategy": "edges-to-center", "step_interval_ms": 120}, None,
                             {"strategy": "column", "step_interval_ms": 400}]
