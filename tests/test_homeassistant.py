"""Home Assistant: the HOME screen and state alerts."""
import asyncio

from vbhub.config import Settings
from vbhub.plugins.homeassistant import (
    HomeAssistantPlugin,
    parse_alerts,
    parse_pairs,
    show_state,
)
from vbhub.render import grid_to_text
from vbhub.store import Store


def test_home_assistant(monkeypatch):
    assert parse_pairs("sensor.outside:Outside, lock.front") == [("sensor.outside", "OUTSIDE"), ("lock.front", "FRONT")]
    assert parse_alerts("cover.garage=open:Garage is open") == [("cover.garage", "open", "GARAGE IS OPEN")]
    assert show_state({"state": "28.4", "attributes": {"unit_of_measurement": "°F"}}) == "28°F"
    assert show_state({"state": "on", "attributes": {"device_class": "garage_door"}}) == "OPEN"
    assert show_state({"state": "locked"}) == "LOCKED"
    monkeypatch.setenv("VBHUB_HA_TOKEN", "t")
    monkeypatch.setenv("VBHUB_HA_ENTITIES", "sensor.outside:OUTSIDE")
    monkeypatch.setenv("VBHUB_HA_ALERTS", "cover.garage=open:GARAGE IS OPEN")
    p = HomeAssistantPlugin(Settings(plugins=["homeassistant"]), None, Store(":memory:"))
    states = {"sensor.outside": {"state": "28", "attributes": {"unit_of_measurement": "°F"}},
              "cover.garage": {"state": "closed"}}

    async def fake(entity):
        return states[entity]
    p.state = fake
    assert "OUTSIDE" in grid_to_text(asyncio.run(p.build())) and "28" in grid_to_text(asyncio.run(p.build()))
    assert asyncio.run(p.watch()) is None
    states["cover.garage"] = {"state": "open"}
    m = asyncio.run(p.watch())
    assert m and "GARAGE IS OPEN" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None
