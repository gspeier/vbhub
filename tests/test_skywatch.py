import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import httpx

from vbhub.config import Settings
from vbhub.plugins.skywatch import (
    SkywatchPlugin,
    asteroid_event,
    calendar_events,
    detail_grid,
    list_grid,
    parse_cad,
    season_start,
)
from vbhub.render import grid_to_text, render_lines
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")
CAD = {"fields": ["des", "orbit_id", "jd", "cd", "dist", "dist_min", "dist_max", "v_rel", "v_inf", "t_sigma_f",
                  "h", "diameter", "diameter_sigma", "fullname"],
       "data": [["2026 XA1", "3", "2461390.1", "2026-Dec-20 03:15", "0.00154", "0.0015", "0.0016", "9.1", "9.0",
                 "00:05", "27.1", None, None, "       (2026 XA1)"],
                ["2026 XB", "1", "1", "2026-Dec-12 10:00", "0.0100", "0.01", "0.01", "5", "5", "x", "28.0", None,
                 None, "       (2026 XB)"],                                    # 3.9 LD and tiny: left out
                ["99942", "206", "2462240.4", "2029-Apr-13 21:46", "0.000254099", "0.00025", "0.00026", "7.42",
                 "5.84", "< 00:01", "19.7", "0.34", "0.04", " 99942 Apophis (2004 MN4)"]]}


def test_equinoxes_and_solstices_match_published_times():
    known = {(2024, 3): "2024-03-20 03:06", (2024, 12): "2024-12-21 09:20", (2026, 12): "2026-12-21 20:50",
             (2027, 12): "2027-12-22 02:42"}
    for (y, m), when in known.items():
        want = dt.datetime.fromisoformat(when).replace(tzinfo=dt.timezone.utc)
        assert abs(season_start(y, m) - want) < dt.timedelta(minutes=5), (y, m)


def test_calendar_events_and_screens_fit():
    events = sorted(calendar_events(dt.date(2026, 12, 3), dt.date(2027, 1, 17), TZ), key=lambda e: e["day"])
    names = [e["name"] for e in events]
    assert names[:3] == ["GEMINIDS", "WINTER SOLSTICE", "URSIDS"] and "FULL COLD MOON" in names
    gem = events[0]
    assert gem["alert"] == dt.date(2026, 12, 13)                     # strong shower, darkish sky
    assert next(e for e in events if e["name"] == "URSIDS")["alert"] is None   # weak, full moon
    for e in events + sorted(calendar_events(dt.date(2027, 1, 1), dt.date(2027, 12, 31), TZ),
                             key=lambda e: e["day"]):
        r = render_lines(["{violet} " + (e.get("title") or e["name"])[:20]] + e["lines"][:5], strict=True)
        assert not r.warnings, e["name"]
    t = grid_to_text(list_grid(events))
    assert "COMING UP IN THE SKY" in t and "DEC 13 GEMINIDS" in t and "DEC 21 WINTER SOLSTICE" in t
    assert "PEAK NIGHT DEC 13" in grid_to_text(detail_grid(gem))


def test_asteroids_close_or_big_only():
    found = parse_cad(CAD, TZ)
    assert [a["who"] for a in found] == ["2026 XA1", "APOPHIS"]
    xa = asteroid_event(found[0])
    assert xa["name"] == "ASTEROID 0.6 LD" and xa["alert"] == dt.date(2026, 12, 19)   # 9:15 PM Central
    t = grid_to_text(detail_grid(xa))
    assert "0.6X MOON'S DISTANCE" in t and "MILES AWAY" in t and "M ACROSS" in t
    assert "ABOUT 340 M ACROSS" in grid_to_text(detail_grid(asteroid_event(found[1])))


class Fake(SkywatchPlugin):
    def __init__(self, now, fail=False):
        def handler(req):
            return httpx.Response(503) if fail else httpx.Response(200, json=CAD)
        super().__init__(Settings(tz="America/Chicago"), httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                         Store(":memory:"))
        self.clock = now

    def now(self):
        return self.clock


def test_build_takes_turns_and_survives_nasa_down():
    p = Fake(dt.datetime(2026, 12, 3, 12, tzinfo=TZ))
    first, second = grid_to_text(asyncio.run(p.build())), grid_to_text(asyncio.run(p.build()))
    assert "COMING UP IN THE SKY" in first and "GEMINIDS METEORS" in second
    assert "ASTEROID 0.6 LD" in grid_to_text(asyncio.run(Fake(dt.datetime(2026, 12, 18, tzinfo=TZ)).build()))
    down = Fake(dt.datetime(2026, 12, 3, 12, tzinfo=TZ), fail=True)
    assert "GEMINIDS" in grid_to_text(asyncio.run(down.build()))


def test_evening_alert_once():
    p = Fake(dt.datetime(2026, 12, 13, 18, 30, tzinfo=TZ))
    assert asyncio.run(p.watch()) is None                            # before 7 PM
    p.clock = dt.datetime(2026, 12, 13, 19, 5, tzinfo=TZ)
    m = asyncio.run(p.watch())
    assert m and "TONIGHT" in grid_to_text(m.grid) and "GEMINIDS METEORS" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None                            # once
    p.clock = dt.datetime(2026, 12, 19, 19, 10, tzinfo=TZ)
    assert "ASTEROID 2026 XA1" in grid_to_text(asyncio.run(p.watch()).grid)
