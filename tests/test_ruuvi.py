"""Ruuvi sensors from the Gateway: the screen, the morning line, and alerts."""
import asyncio
import time

import httpx
import pytest

from vbhub.config import Settings
from vbhub.options import SettingError
from vbhub.plugins.ruuvi import RuuviPlugin, parse_alerts, parse_sensors, short_id
from vbhub.render import grid_to_text
from vbhub.store import Store


def tag(temp_c, hum=None, ago=0):
    t = {"rssi": -60, "timestamp": str(int(time.time() - ago)), "data": "0201", "dataFormat": 5,
         "temperature": temp_c, "voltage": 2.9}
    if hum is not None:
        t["humidity"] = hum
    return t


class Gateway:
    """A fake Ruuvi Gateway: answers GET /history with whatever tags are set."""

    def __init__(self, token=None):
        self.tags, self.token, self.calls = {}, token, 0

    def handler(self, request):
        self.calls += 1
        assert request.url.path == "/history"
        if self.token and request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401)
        return httpx.Response(200, json={"data": {"coordinates": "", "timestamp": str(int(time.time())),
                                                  "gw_mac": "AA:BB:CC:00:00:01", "tags": self.tags}})


def make(monkeypatch, gw, **env):
    monkeypatch.setenv("VBHUB_RUUVI_HOST", "192.168.1.60")
    for k, v in env.items():
        monkeypatch.setenv(f"VBHUB_RUUVI_{k.upper()}", v)
    http = httpx.AsyncClient(transport=httpx.MockTransport(gw.handler))
    p = RuuviPlugin(Settings(plugins=["ruuvi"]), http, Store(":memory:"))
    sent = []

    async def alert(title, message, priority="high"):
        sent.append(title)
    p.alert = alert
    return p, sent


def fresh(p):
    p._fetched = 0          # skip the 20-second shared poll, as if time had passed


def test_parsing():
    assert short_id("aa:bb:cc:dd:9c:2c") == "9C2C"
    assert parse_sensors("Inside=9c2c, GARAGE=AA:BB:CC:DD:1A:2B") == [("INSIDE", "9C2C"), ("GARAGE", "1A2B")]
    assert parse_alerts("FREEZER>10, basement > 60%, GARAGE<-5") == [
        ("FREEZER", ">", 10.0, "temperature"), ("BASEMENT", ">", 60.0, "humidity"), ("GARAGE", "<", -5.0, "temperature")]
    with pytest.raises(SettingError):
        parse_alerts("FREEZER is warm")


def test_screen_names_and_units(monkeypatch):
    gw = Gateway(token="tok")
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(20.0, 35.2), "AA:BB:CC:DD:1A:2B": tag(-0.5, 62),
               "11:22:33:44:55:66": {"rssi": -80, "timestamp": "1", "data": "ff"}}     # not a Ruuvi sensor
    p, _ = make(monkeypatch, gw, token="tok", sensors="INSIDE=9C2C,GARAGE=1A2B,FREEZER=7777")
    text = grid_to_text(asyncio.run(p.build()))
    assert "SENSORS" in text and "INSIDE" in text and "68° 35%" in text
    assert "GARAGE" in text and "31° 62%" in text
    assert "FREEZER" in text and "NO SIGNAL" in text                  # listed but never heard


def test_blank_names_show_every_sensor(monkeypatch):
    gw = Gateway()
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(21.0)}
    p, _ = make(monkeypatch, gw)
    assert "RUUVI 9C2C" in grid_to_text(asyncio.run(p.build()))


def test_wrong_token_says_so(monkeypatch):
    gw = Gateway(token="right")
    p, _ = make(monkeypatch, gw, token="wrong")
    with pytest.raises(ValueError, match="TOKEN"):
        asyncio.run(p.build())


def test_morning_line(monkeypatch):
    gw = Gateway()
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(20.0, 35), "AA:BB:CC:DD:1A:2B": tag(-0.5, 62)}
    p, _ = make(monkeypatch, gw, sensors="INSIDE=9C2C,GARAGE=1A2B")
    [line] = asyncio.run(p.morning_lines())
    assert line.startswith("INSIDE 68°") and line.endswith("GARAGE 31°")
    monkeypatch.setenv("VBHUB_RUUVI_MORNING", "GARAGE")
    p2, _ = make(monkeypatch, gw, sensors="INSIDE=9C2C,GARAGE=1A2B")
    [only] = asyncio.run(p2.morning_lines())
    assert only.startswith("GARAGE") and only.endswith("31° 62%")


def test_alerts_need_two_bad_checks_then_rearm(monkeypatch):
    gw = Gateway()
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(-15.0)}                         # 5°F: fine
    p, sent = make(monkeypatch, gw, sensors="FREEZER=9C2C", alerts="FREEZER>10")
    assert asyncio.run(p.watch()) is None
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(-10.0)}                         # 14°F: too warm
    fresh(p)
    assert asyncio.run(p.watch()) is None                               # one bad check isn't enough
    fresh(p)
    m = asyncio.run(p.watch())
    assert m and "FREEZER IS 14°" in grid_to_text(m.grid) and sent == ["Freezer Is 14°"]
    fresh(p)
    assert asyncio.run(p.watch()) is None                               # once, not every minute
    assert "■FREEZER" in grid_to_text(asyncio.run(p.build()))         # a red tile marks it on the screen
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(-15.0)}
    fresh(p)
    asyncio.run(p.watch())
    assert sent[-1].startswith("Freezer is back to 5°")


def test_silent_sensor_gets_one_phone_alert(monkeypatch):
    gw = Gateway()
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(20.0, ago=2 * 3600)}
    p, sent = make(monkeypatch, gw, sensors="INSIDE=9C2C")
    asyncio.run(p.watch())
    fresh(p)
    asyncio.run(p.watch())
    assert sent == ["Inside sensor is silent"]
    assert "NO SIGNAL" in grid_to_text(asyncio.run(p.build()))


def test_long_names_are_shortened_without_breaking_the_red_tile(monkeypatch):
    gw = Gateway()
    gw.tags = {"AA:BB:CC:DD:9C:2C": tag(-10.0, 80)}
    p, _ = make(monkeypatch, gw, sensors="BASEMENT CHEST FREEZER=9C2C", alerts="BASEMENT CHEST FREEZER>10")
    row = grid_to_text(asyncio.run(p.build())).split(" | ")[1]
    assert row.startswith("■BASEMENT") and row.endswith("14° 80%") and "{" not in row


def test_alert_for_unknown_sensor_is_a_setting_error(monkeypatch):
    with pytest.raises(SettingError, match="GARAGE"):
        make(monkeypatch, Gateway(), sensors="FREEZER=9C2C", alerts="GARAGE<32")
