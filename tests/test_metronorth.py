import asyncio
import datetime as dt
import io
import zipfile

import httpx

from vbhub.config import Settings
from vbhub.plugins.metronorth import (
    NY,
    MetroNorthPlugin,
    build_index,
    next_trains,
    running,
    station_grid,
)
from vbhub.render import grid_to_text, render_lines


def feed() -> bytes:
    files = {
        "stops.txt": "stop_id,stop_name\n1,Grand Central\n50,Crestwood\n56,White Plains\n94,Southeast\n",
        "trips.txt": "route_id,service_id,trip_id,trip_headsign\n"
                     "H,WKDY,s1,Grand Central\nH,WKDY,s2,Grand Central\nH,WKDY,n1,Southeast\n"
                     "H,WKND,s3,Grand Central\nH,WKDY,late,Grand Central\nH,WKDY,end,Crestwood\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                          "s1,06:30:00,06:36:00,50,5\ns1,07:11:00,07:11:00,1,9\n"
                          "s2,12:47:00,12:47:00,50,5\ns2,13:21:00,13:21:00,1,9\n"
                          "n1,12:30:00,12:30:00,1,1\nn1,13:03:00,13:03:00,50,5\nn1,13:40:00,13:40:00,94,12\n"
                          "s3,09:10:00,09:10:00,50,5\ns3,09:44:00,09:44:00,1,9\n"
                          "late,24:20:00,24:20:00,50,5\nlate,24:55:00,24:55:00,1,9\n"
                          "end,00:10:00,00:10:00,1,1\nend,00:45:00,00:45:00,50,5\n",
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                        "WKDY,1,1,1,1,1,0,0,20261004,20270601\nWKND,0,0,0,0,0,1,1,20261004,20270601\n",
        "calendar_dates.txt": "service_id,date,exception_type\nWKDY,20261225,2\nWKND,20261225,1\n",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def ny(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=NY)


def test_index_keeps_only_this_station_and_knows_direction():
    idx = build_index(feed(), "crestwood")
    assert idx["station"] == "Crestwood"
    ways = {(t[1], t[2]) for t in idx["trains"]}
    assert (6 * 3600 + 36 * 60, "south") in ways and (13 * 3600 + 3 * 60, "north") in ways
    assert all(t[1] != 45 * 60 for t in idx["trains"])                # a train that ends here doesn't leave
    assert running(idx, dt.date(2026, 12, 3)) == {"WKDY"}
    assert running(idx, dt.date(2026, 12, 25)) == {"WKND"}            # Christmas: holiday schedule


def test_next_trains_each_way_and_after_midnight():
    idx = build_index(feed(), "Crestwood")
    got = next_trains(idx, ny(2026, 12, 3, 12, 26))
    assert got["south"][0] == ny(2026, 12, 3, 12, 47) and got["south"][1] == ny(2026, 12, 3, 13, 21)
    assert got["north"] == (ny(2026, 12, 3, 13, 3), "SOUTHEAST")
    late = next_trains(idx, ny(2026, 12, 4, 0, 5))                      # Thursday's 12:20 AM train
    assert late["south"][0] == ny(2026, 12, 4, 0, 20)
    sat = next_trains(idx, ny(2026, 12, 5, 8, 0))
    assert sat["south"][0] == ny(2026, 12, 5, 9, 10)


def test_screen_fits_and_reads_well():
    idx = build_index(feed(), "Crestwood")
    now = ny(2026, 12, 3, 12, 26)
    lines_ok = render_lines(["{blue} CRESTWOOD NY 10:26A", "TO GRAND CENTRAL", "10:47 AM  ARR 11:21 AM"], strict=True)
    assert not lines_ok.warnings
    t = grid_to_text(station_grid(idx["station"], "Harlem Line", now, next_trains(idx, now)))
    assert "CRESTWOOD NY 12:26P" in t and "12:47 PM  ARR 1:21 PM" in t and "NORTH TO SOUTHEAST" in t
    assert "HARLEM LINE" in t
    assert "NO MORE TRAINS" in grid_to_text(station_grid("Crestwood", "Harlem Line", now, {}))


def test_plugin_downloads_once_and_keeps_last_copy(tmp_path):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, content=feed()) if len(calls) == 1 else httpx.Response(503)

    s = Settings(tz="America/Chicago")
    s.db_path = str(tmp_path / "vbhub.db")

    class P(MetroNorthPlugin):
        def _now(self):
            return ny(2026, 12, 3, 12, 26)

    p = P(s, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert "12:47 PM" in grid_to_text(asyncio.run(p.build()))
    assert "12:47 PM" in grid_to_text(asyncio.run(p.build())) and len(calls) == 1
    p2 = P(s, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    p2._cache.touch()
    import os
    os.utime(p2._cache, (0, 0))                                         # a week old: refresh fails, old copy used
    assert "12:47 PM" in grid_to_text(asyncio.run(p2.build())) and len(calls) == 2
    asyncio.run(p2.build())
    assert len(calls) == 2                                              # waits an hour before trying again
