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


# ---------------------------------------------------------- Ruuvi Cloud ----
V5 = "0201061BFF99040512FC5394C37C0004FFFC040CAC364200CDCBB8334C884F"   # Ruuvi's own example: 24.3°C, 53.49%


def test_decoding_matches_ruuvis_examples():
    from vbhub.plugins.ruuvi import decode
    assert decode(V5) == {"t": 24.3, "h": 53.49, "v": 2.977}
    assert decode("03291A1ECE1EFC18F94202CA0B53") == {"t": 26.3, "h": 20.5, "v": 2.899}     # older firmware
    assert decode("0580" + "00" * 22) is None                                              # "no reading"
    assert decode("0201061BFF9904E1" + "00" * 20) is None                                  # not a format we read
    assert decode("zz") is None and decode("051") is None


class Cloud:
    def __init__(self):
        self.sensors, self.status = [], 200

    def handler(self, request):
        assert request.url.host == "network.ruuvi.com" and request.url.path == "/sensors-dense"
        assert request.url.params["measurements"] == "true"
        if self.status != 200 or request.headers.get("authorization") != "Bearer 1234/abc":
            return httpx.Response(401, json={"result": "error"})
        return httpx.Response(200, json={"result": "success", "data": {"sensors": self.sensors}})


def cloud_plugin(monkeypatch, cloud, **env):
    monkeypatch.setenv("VBHUB_RUUVI_SOURCE", "cloud")
    monkeypatch.setenv("VBHUB_RUUVI_CLOUD_TOKEN", "1234/abc")
    monkeypatch.delenv("VBHUB_RUUVI_HOST", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(f"VBHUB_RUUVI_{k.upper()}", v)
    http = httpx.AsyncClient(transport=httpx.MockTransport(cloud.handler))
    return RuuviPlugin(Settings(plugins=["ruuvi"]), http, Store(":memory:"))


def sensor(mac, name, data, ago=60, offset=0.0):
    return {"sensor": mac, "name": name, "offsetTemperature": offset, "offsetHumidity": 0,
            "measurements": [{"gwmac": "AA:BB:CC:00:00:01", "rssi": -70, "data": data,
                              "timestamp": int(time.time() - ago - 600)},
                             {"gwmac": "AA:BB:CC:00:00:01", "rssi": -70, "data": data,
                              "timestamp": int(time.time() - ago)}]}


def test_cloud_uses_ruuvi_station_names_and_offsets(monkeypatch):
    cloud = Cloud()
    cloud.sensors = [sensor("CA:FE:00:00:9C:2C", "Cabin", V5, offset=-1.0),
                     sensor("CA:FE:00:00:1A:2B", "Shed", "0580" + "00" * 22)]   # no usable reading: left out
    p = cloud_plugin(monkeypatch, cloud)
    assert p.interval == 300                                                      # every 5 minutes
    text = grid_to_text(asyncio.run(p.build()))
    assert "CABIN" in text and "74° 53%" in text                                  # (24.3 - 1.0)°C = 74°F
    assert "SHED" not in text


def test_cloud_with_your_own_names(monkeypatch):
    cloud = Cloud()
    cloud.sensors = [sensor("CA:FE:00:00:9C:2C", "Cabin", V5)]
    p = cloud_plugin(monkeypatch, cloud, sensors="LIVING ROOM=9C2C")
    assert "LIVING ROOM" in grid_to_text(asyncio.run(p.build()))


def test_cloud_sign_in_problem_says_what_to_do(monkeypatch):
    cloud = Cloud()
    cloud.status = 401
    p = cloud_plugin(monkeypatch, cloud)
    with pytest.raises(ValueError, match="setup-ruuvi-cloud"):
        asyncio.run(p.build())
    monkeypatch.delenv("VBHUB_RUUVI_CLOUD_TOKEN")
    p2 = RuuviPlugin(Settings(plugins=["ruuvi"]), None, Store(":memory:"))
    with pytest.raises(ValueError, match="setup-ruuvi-cloud"):
        asyncio.run(p2.build())
