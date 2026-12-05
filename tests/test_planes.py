"""Planes overhead."""
from vbhub.plugins.planes import nearest, plane_grid
from vbhub.render import grid_to_text


def test_planes():
    s = lambda cs, lat, lon, alt, ground=False, climb=-4.0: [  # noqa: E731
        "abc", cs, "US", 0, 0, lon, lat, alt, ground, 100, 0, climb, None, alt, None, False, 0]
    data = {"states": [s("DAL1234 ", 45.0, -93.3, 1000), s("SKW99", 45.2, -93.6, 3000), s("N123", 45.0, -93.3, 0, True)]}
    p = nearest(data, 45.0, -93.3)
    assert p["callsign"] == "DAL1234" and round(p["alt_ft"]) == 3281
    route = {"airline": {"name": "Delta Air Lines"}, "origin": {"municipality": "Atlanta"},
             "destination": {"municipality": "Minneapolis"}}
    out = grid_to_text(plane_grid(p, route))
    assert "OVERHEAD NOW" in out and "DELTA AIR LINES 1234" in out and "TO MINNEAPOLIS" in out
    assert "3,300 FT DESCENDING" in " ".join(out.split())
    assert "DAL1234" in grid_to_text(plane_grid(p, None))
