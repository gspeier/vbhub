from vbhub.plugins.base import to_grid
from vbhub.plugins.weather import format_weather

SAMPLE = {
    "current": {"temperature_2m": 18.4, "weather_code": 73, "wind_speed_10m": 11.2},
    "daily": {"temperature_2m_max": [24.1], "temperature_2m_min": [9.6],
              "precipitation_probability_max": [70]},
}


def test_format_weather_fits_board():
    lines = format_weather(SAMPLE, "Minneapolis")
    assert lines[:5] == ["MINNEAPOLIS", "NOW 18° SNOW", "HI 24°  LO 10°", "WIND 11 MPH", "PRECIP 70%"]
    grid, warnings = to_grid(lines)
    assert not warnings
    assert grid[5] == [67] * 22  # blue bar: below freezing


def test_five_day_forecast_layout():
    import datetime as dt

    from vbhub.plugins.forecast import day_row, forecast_lines
    from vbhub.render import cell_len, grid_to_text
    data = {"daily": {"time": ["2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07"],
                      "temperature_2m_max": [34.2, 28, 31, 22, 65],
                      "temperature_2m_min": [21, 12, 18, -24.6, 40],
                      "weather_code": [73, 0, 2, 75, 66],
                      "precipitation_probability_max": [60, 0, 10, 90, 80]}}
    lines = forecast_lines(data, "MINNEAPOLIS")
    assert lines[0] == "MINNEAPOLIS 5-DAY" and len(lines) == 6
    grid, warnings = to_grid(lines)
    assert not warnings
    t = grid_to_text(grid)
    assert "THU 34/21   SNOW 60%" in t and "FRI 28/12   CLEAR" in t
    assert "SUN 22/-25  HVY SNOW" in t                     # % dropped: no room
    assert "MON 65/40   FRZ RAIN" in t
    assert grid[1][0] == 66 and grid[4][0] == 67 and grid[5][0] == 65   # green 34, blue 22, yellow 65
    assert cell_len(day_row(dt.date(2027, 1, 4), -12, -25, 85, 70, "fahrenheit")) <= 22
    assert forecast_lines(data, "{blue} TURIN")[0] == "{blue} TURIN 5-DAY"
