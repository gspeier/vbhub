"""Smoker: push, FireBoard, ready and pit alerts."""
import asyncio

import httpx

from vbhub.config import Settings
from vbhub.plugins.smoker import SmokerPlugin, describe, parse_fireboard, parse_label
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store


def txt(out):
    return grid_to_text(out.grid if isinstance(out, Message) else out)


TWO_FIREBOARDS = [
    {"title": "Yoder", "uuid": "a1",
     "channels": [{"channel": 1, "channel_label": "Pit"}, {"channel": 2, "channel_label": "Brisket 203"},
                  {"channel": 3, "channel_label": "Channel 3"}],
     "latest_temps": [{"channel": 1, "temp": 251.2, "degreetype": 2}, {"channel": 2, "temp": 165.4, "degreetype": 2},
                      {"channel": 3, "temp": 41.0, "degreetype": 2}]},
    {"title": "Kitchen", "uuid": "b2",
     "channels": [{"channel": 1, "channel_label": "Chicken", "alerts": [{"temp_max": 165}]},
                  {"channel": 2, "channel_label": "Oven"}],
     "latest_temps": [{"channel": 1, "temp": 60.0, "degreetype": 1}, {"channel": 2, "temp": 176.7, "degreetype": 1}]},
    {"title": "Spare", "uuid": "c3", "channels": [{"channel": 1, "channel_label": "Pit"}], "latest_temps": []},
]


class FakeFireBoard(SmokerPlugin):
    def __init__(self, devices, monkeypatch, ranges=""):
        monkeypatch.setenv("VBHUB_SMOKER_SOURCE", "fireboard")
        monkeypatch.setenv("VBHUB_FIREBOARD_TOKEN", "tok")
        monkeypatch.setenv("VBHUB_SMOKER_PIT_RANGES", ranges)
        super().__init__(Settings(), None, Store(":memory:"))
        self.calls, self.devices_json = [], devices

        def handler(req):
            self.calls.append(req.headers.get("authorization"))
            return httpx.Response(200, json=self.devices_json)
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))


# The shape of a real account: an unnamed FireBoard, a Spark, and a Yoder with a fan channel 0.
REAL_ACCOUNT = [
    {"title": "FireBoard", "channels": [{"channel": 0, "channel_label": "Channel (null)"},
                                        {"channel": 1, "channel_label": "Channel 1", "temp_max": 200}],
     "latest_temps": [{"channel": 0, "temp": 0, "degreetype": 2}, {"channel": 1, "temp": 120, "degreetype": 2}]},
    {"title": "Spark", "channels": [{"channel": 1, "channel_label": "Instant Probe"}],
     "latest_temps": [{"channel": 1, "temp": 140, "degreetype": 2}]},
    {"title": "Yoder 640s", "channels": [{"channel": 0, "channel_label": "Channel (null)"},
                                         {"channel": 1, "channel_label": "Pit"},
                                         {"channel": 2, "channel_label": "Probe 1", "temp_max": 150},
                                         {"channel": 3, "channel_label": "Pork Shoulder 195"}],
     "latest_temps": [{"channel": 0, "temp": 0, "degreetype": 2}, {"channel": 1, "temp": 240, "degreetype": 2},
                      {"channel": 2, "temp": 100, "degreetype": 2}, {"channel": 3, "temp": 150, "degreetype": 2}]},
]


# ---------------------------------------------------------------- smoker ----
def test_smoker_push_ready_once_and_screen():
    p = SmokerPlugin(Settings(), None, Store(":memory:"))
    ev = lambda **kw: asyncio.run(p.handle_event(kw))
    assert asyncio.run(p.build()) is None
    assert ev(pit=251, probes=[{"name": "Brisket", "temp": 165, "target": 203}]) is None
    screen = to_ascii(asyncio.run(p.build()))
    assert "SMOKER" in screen and "PIT 251" in screen and "BRISKET" in screen and "165/203" in screen
    m = ev(pit=250, probes=[{"name": "Brisket", "temp": 203.4, "target": 203}])
    assert m.priority == 95 and "BRISKET IS READY!" in grid_to_text(m.frames[0][0])
    assert ev(pit=250, probes=[{"name": "Brisket", "temp": 204, "target": 203}]) is None


def test_smoker_pit_alert_needs_three_bad_readings():
    p = SmokerPlugin(Settings(), None, Store(":memory:"))
    outs = [asyncio.run(p.handle_event({"pit": 180, "probes": []})) for _ in range(3)]
    assert outs[0] is None and outs[1] is None and "PIT TOO COLD" in txt(outs[2])


def test_two_fireboards_stay_separate():
    devs = parse_fireboard(TWO_FIREBOARDS)
    assert set(devs) == {"YODER", "KITCHEN"}                                 # Spare isn't reporting
    y, k = devs["YODER"], devs["KITCHEN"]
    assert round(y["pit"]) == 251 and [(p["name"], p["target"]) for p in y["probes"]] == [("BRISKET", 203.0), ("PROBE 3", None)]
    assert round(k["pit"]) == 350                                            # 176.7 C -> F
    assert k["probes"][0]["name"] == "CHICKEN" and k["probes"][0]["target"] == 165   # from the app's alert setting
    assert "channel 2: \"Brisket 203\" -> probe BRISKET, target 203°" in "\n".join(describe(TWO_FIREBOARDS))


def test_fireboard_rotation_and_polling(monkeypatch):
    p = FakeFireBoard(TWO_FIREBOARDS, monkeypatch)
    assert p.next_sleep() == 300                                             # nothing cooking yet
    asyncio.run(p.watch())
    assert p.calls == ["Token tok"] and p.next_sleep() == 60                  # one call covers both FireBoards
    screens = [to_ascii(asyncio.run(p.build())) for _ in range(2)]
    assert any("YODER" in s and "PIT 251" in s and "165/203" in s for s in screens)
    assert any("KITCHEN" in s and "CHICKEN" in s for s in screens)
    assert 60 / p.next_sleep() * 5 <= 17                                     # within FireBoard's 17 calls / 5 min


def test_fireboard_ready_and_per_device_pit_ranges(monkeypatch):
    devs = [dict(TWO_FIREBOARDS[0], latest_temps=[{"channel": 1, "temp": 251, "degreetype": 2},
                                                  {"channel": 2, "temp": 203.5, "degreetype": 2}]),
            TWO_FIREBOARDS[1]]
    p = FakeFireBoard(devs, monkeypatch, ranges="Kitchen:300-450")
    m = asyncio.run(p.watch())
    assert "BRISKET IS READY!" in grid_to_text(m.frames[0][0]) and "YODER" in grid_to_text(m.grid)
    # the Kitchen oven at 350 is fine under its own range, so no pit alerts over three polls
    for _ in range(3):
        assert asyncio.run(p.watch()) is None


def test_real_account_shape():
    devs = parse_fireboard(REAL_ACCOUNT)
    assert set(devs) == {"FIREBOARD", "YODER 640S"}                        # Spark ignored by default
    assert [p["name"] for p in devs["FIREBOARD"]["probes"]] == ["PROBE 1"]  # fan channel 0 skipped
    y = devs["YODER 640S"]
    assert y["pit"] == 240
    assert [(p["name"], p["target"]) for p in y["probes"]] == [("PROBE 1", 150.0), ("PORK", 195.0)]
    assert set(parse_fireboard(REAL_ACCOUNT, ignore=[])) == {"FIREBOARD", "SPARK", "YODER 640S"}
    listing = "\n".join(describe(REAL_ACCOUNT))
    assert "(null)" not in listing and "Spark: ignored" in listing and "INSTANT PROB" not in listing


def test_label_conventions():
    assert parse_label("Brisket 203", 2) == ("BRISKET", 203.0, False)
    assert parse_label("Pork butt: 195°F", 3) == ("PORK BUTT", 195.0, False)
    assert parse_label("Pit", 1) == ("PIT", None, True)
    assert parse_label("Ambient 250", 1) == ("AMBIENT", None, True)          # a pit's number isn't a target
    assert parse_label("Channel 4", 4) == ("PROBE 4", None, False)
    assert parse_label(None, 5) == ("PROBE 5", None, False)
