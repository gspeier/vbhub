"""Weather places and alerts, northern lights, word of the day, trivia, sun and moon, art."""
import asyncio
import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest

from vbhub import charset
from vbhub.config import Settings
from vbhub.plugins import to_grid
from vbhub.plugins.art import PALETTES, ArtPlugin, art_grid, lit, theme_for
from vbhub.plugins.aurora import AuroraPlugin, chance, kp_needed, parse_kp, tonight_max
from vbhub.plugins.morning import MorningPlugin
from vbhub.plugins.nws import NWSPlugin, in_us
from vbhub.plugins.sky import SkyPlugin, full_moon_tonight, moon, moon_name, phase_times
from vbhub.plugins.trivia import TriviaPlugin
from vbhub.plugins.weather import WeatherPlugin, extra_places
from vbhub.plugins.word import DATA, WordPlugin, word_grid
from vbhub.render import grid_to_text, to_ascii
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")
OPEN_METEO = {"current": {"temperature_2m": 18.2, "weather_code": 71, "wind_speed_10m": 9},
              "daily": {"temperature_2m_max": [24], "temperature_2m_min": [9], "precipitation_probability_max": [40]}}


@pytest.fixture(autouse=True)
def places(monkeypatch):
    monkeypatch.setenv("VBHUB_WEATHER_LAT", "44.9778")
    monkeypatch.setenv("VBHUB_WEATHER_LON", "-93.2650")
    monkeypatch.setenv("VBHUB_WEATHER_LABEL", "Minneapolis")
    monkeypatch.setenv("VBHUB_WEATHER_PLACES", "Duluth|46.7867|-92.1005; bad entry")


class Trip:
    """Stands in for the trip plugin: one trip, under way, now in Milan."""
    async def _trips(self):
        today = dt.datetime.now(TZ).date()
        d = lambda n: (today + dt.timedelta(days=n)).isoformat()
        return [{"name": "Europe", "start": d(-3), "end": d(5),
                 "legs": [{"city": "Paris", "arrive": d(-3), "depart": d(-1)},
                          {"city": "Milan", "arrive": d(-1), "depart": d(5)}]}]

    async def _place(self, leg):
        return {"Paris": {"lat": 48.86, "lon": 2.35}, "Milan": {"lat": 45.46, "lon": 9.19}}[leg["city"]]


def fake(plugin, handler):
    async def fetch_json(url, params=None, ttl=0, headers=None):
        return handler(url, params or {})
    plugin.fetch_json = fetch_json
    return plugin


# ------------------------------------------------------------------- weather ----
def test_weather_takes_turns_between_home_ely_and_the_trip():
    seen = []
    w = fake(WeatherPlugin(Settings(), None), lambda url, p: (seen.append(p["latitude"]), OPEN_METEO)[1])
    w.peers = {"trip": Trip()}
    labels = [grid_to_text(to_grid(asyncio.run(w.build()))[0]).split(" | ")[0] for _ in range(4)]
    assert labels == ["MINNEAPOLIS", "DULUTH", "MINNEAPOLIS", "■ MILAN"]          # trips get a blue tile
    assert seen == [44.9778, 46.7867, 44.9778, 45.46]
    assert [p["name"] for p in extra_places(Settings())] == ["DULUTH"]              # the bad entry is skipped


def test_nws_alerts_for_us_places_only_and_home_warnings_interrupt():
    feature = lambda event, i: {"properties": {"id": f"urn:{i}", "event": event, "status": "Actual",
                                                "ends": "2026-12-04T18:00:00-06:00"}}
    calls = []

    def nws(url, p):
        calls.append(p["point"])
        if p["point"].startswith("44.97"):
            return {"features": [feature("Winter Storm Warning", 1), feature("Wind Chill Advisory", 2)]}
        return {"features": [feature("Winter Weather Advisory", 3)]}
    n = fake(NWSPlugin(Settings(), None, Store(":memory:")), nws)
    n.peers = {"trip": Trip()}
    screen = grid_to_text(asyncio.run(n.build()))
    assert "WINTER STORM WARNING" in screen and "MINNEAPOLIS" in screen and "+1 MORE" in screen
    assert {a["place"] for a in asyncio.run(n.active())} == {"MINNEAPOLIS", "DULUTH"}
    assert not any(c.startswith("45.46") for c in calls) and not in_us({"lat": 45.46, "lon": 9.19})   # none for Milan
    msg = asyncio.run(n.watch())
    assert "WINTER STORM" in grid_to_text(msg.grid) and msg.priority == 90 and not msg.bypass_quiet
    assert asyncio.run(n.watch()) is None                                          # once per alert


# ------------------------------------------------------------------- aurora -----
KP_ROWS = [["time_tag", "kp", "observed", "noaa_scale"],
           ["2026-12-04 00:00:00", "3.33", "observed", None],
           ["2026-12-04 03:00:00", "5.67", "estimated", "G2"],
           ["2026-12-04 06:00:00", "6.00", "predicted", "G2"]]


def test_kp_parsing_and_thresholds():
    rows = parse_kp(KP_ROWS)
    assert rows == parse_kp([{"time_tag": r[0], "kp": r[1], "observed": r[2]} for r in KP_ROWS[1:]])
    assert kp_needed(44.98) == 6 and kp_needed(46.79) == 5
    evening = dt.datetime(2026, 12, 3, 20, 0, tzinfo=TZ)
    assert tonight_max(rows, evening) == 6.0
    assert chance(6.0, 5) == "LIKELY" and chance(5.67, 6) == "POSSIBLE" and chance(2, 6) == ""


def test_aurora_screen_only_on_good_nights():
    clouds = {"hourly": {"time": [f"2026-12-03T{h:02d}:00" for h in range(24)] + [f"2026-12-04T{h:02d}:00" for h in range(24)],
                         "cloud_cover": [10] * 48}}
    a = fake(AuroraPlugin(Settings(), None, Store(":memory:")),
             lambda url, p: KP_ROWS if "swpc" in url else clouds)
    a._now = lambda: dt.datetime(2026, 12, 3, 20, 0, tzinfo=TZ)
    text = grid_to_text(asyncio.run(a.build()))
    assert "AURORA TONIGHT" in text and "DULUTH" in text and "LIKELY" in text and "CLEAR SKIES" in text
    quiet = fake(AuroraPlugin(Settings(), None), lambda url, p: [KP_ROWS[0], ["2026-12-04 03:00:00", "2.0", "predicted"]]
                 if "swpc" in url else clouds)
    quiet._now = a._now
    assert asyncio.run(quiet.build()) is None


# --------------------------------------------------------------------- word -----
def test_italian_words_all_fit_and_rotate_daily():
    raw = json.loads((DATA / "words-italian.json").read_text())["words"]
    w = WordPlugin(Settings(), None)
    words = w.words()
    assert len(words) == len(raw) >= 100
    assert len({w.word_for(dt.date(2027, 1, 1) + dt.timedelta(days=i))["word"] for i in range(len(words))}) == len(words)
    text = grid_to_text(word_grid({"word": "Caffè", "say": "kaf-FEH", "means": "espresso"}, "italian"))
    assert "PAROLA DEL GIORNO" in text and "CAFFE" in text and "(KAF-FEH)" in text


def test_flag_white_stripe_is_the_boards_own_white():
    charset.configure(white_board=True)
    try:
        grid = word_grid({"word": "CIAO", "say": "CHOW", "means": "HI"}, "italian")
        row = grid[0]
        i = row.index(66)
        assert row[i:i + 3] == [66, 0, 63]                     # green, blank (white board), red
    finally:
        charset.configure()
    row = word_grid({"word": "CIAO", "say": "CHOW", "means": "HI"}, "italian")[0]
    i = row.index(66)
    assert row[i:i + 3] == [66, 69, 63]                        # black board: a real white tile


# ------------------------------------------------------------------- trivia -----
def test_trivia_asks_then_answers():
    api = {"response_code": 0, "results": [
        {"category": "Entertainment%3A%20Film", "difficulty": "easy",
         "question": "Who%20directed%20the%201993%20film%20%22Jurassic%20Park%22%3F",
         "correct_answer": "Steven%20Spielberg"},
        {"category": "Entertainment%3A%20Japanese%20Anime%20%26%20Manga", "difficulty": "easy",
         "question": "Skip%20me%3F", "correct_answer": "Yes"},
        {"category": "History", "difficulty": "hard", "question": "Too%20hard%3F", "correct_answer": "Yes"}]}
    t = fake(TriviaPlugin(Settings(), None, Store(":memory:")),
             lambda url, p: {"token": "abc"} if "token" in url else api)
    q = grid_to_text(asyncio.run(t.build()))
    assert "TRIVIA" in q and "JURASSIC PARK" in q and "SPIELBERG" not in q
    a = grid_to_text(t.follow_up())                                # the very next screen
    assert "ANSWER" in a and "STEVEN SPIELBERG" in a
    assert t.follow_up() is None                                   # handed over once


def test_rotation_shows_the_trivia_answer_right_after_the_question():
    from vbhub.rotation import Rotator
    api = {"response_code": 0, "results": [
        {"category": "Geography", "difficulty": "easy", "question": f"Question%20{n}%3F", "correct_answer": f"Answer%20{n}"}
        for n in (1, 2)]}
    t = fake(TriviaPlugin(Settings(), None, Store(":memory:")), lambda url, p: {"token": "a"} if "token" in url else api)

    class Sched:
        sent, current = [], None

        def submit(self, m):
            self.sent.append(m)
    s = Sched()
    r = Rotator(Settings(), s, {"trivia": t})
    r.config = {"blocks": [], "default": ["trivia"]}
    for _ in range(4):
        asyncio.run(r.step())
    shown = [grid_to_text(m.grid) for m in s.sent]
    assert "QUESTION 1" in shown[0] and "ANSWER 1" in shown[1]
    assert "QUESTION 2" in shown[2] and "ANSWER 2" in shown[3]


# ---------------------------------------------------------------------- sky -----
def test_moon_phases_match_published_times():
    fulls = phase_times(dt.datetime(2024, 12, 20, tzinfo=dt.timezone.utc), full=True)
    known = dt.datetime(2024, 12, 15, 9, 2, tzinfo=dt.timezone.utc)
    assert min(abs((f - known).total_seconds()) for f in fulls) < 300
    assert moon(dt.datetime(2024, 12, 15, 9, 0, tzinfo=dt.timezone.utc))["phase"] == "FULL MOON"
    full = full_moon_tonight(dt.datetime(2024, 12, 14, 12, 30, tzinfo=TZ))
    assert full and moon_name(full, TZ) == "COLD"
    assert full_moon_tonight(dt.datetime(2024, 12, 10, 12, 30, tzinfo=TZ)) is None


def test_sky_screen_and_morning_line():
    sun = {"daily": {"time": ["2026-12-02", "2026-12-03", "2026-12-04"],
                     "sunrise": ["2026-12-02T07:37", "2026-12-03T07:38", "2026-12-04T07:39"],
                     "sunset": ["2026-12-02T16:32", "2026-12-03T16:32", "2026-12-04T16:32"],
                     "daylight_duration": [31814, 31740, 31670]}}
    s = fake(SkyPlugin(Settings(), None), lambda url, p: sun)
    s._now = lambda: dt.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
    text = to_ascii(asyncio.run(s.build()))
    assert "SUNRISE          7:38A" in text and "-1M 14S" in text and "MOON" in text
    lines = asyncio.run(s.morning_lines(dt.date(2026, 12, 3)))
    assert any("7:38A" in x and "4:32P" in x for x in lines)
    s._now = lambda: dt.datetime(2026, 12, 23, 9, 0, tzinfo=TZ)                  # full moon that evening
    assert "FULL MOON" in grid_to_text(asyncio.run(s.build()))


def test_morning_summary_adds_sun_when_theres_room():
    class Sky:
        async def morning_lines(self, today):
            return ["SUN 7:38A        4:32P"]
    m = MorningPlugin(Settings(), None)
    m.peers = {"sky": Sky()}
    assert "SUN 7:38A" in grid_to_text(asyncio.run(m.build()))


# ---------------------------------------------------------------------- art -----
def test_art_follows_the_season_and_never_goes_flat():
    assert theme_for(dt.date(2026, 12, 3)) == "christmas" and theme_for(dt.date(2026, 12, 30)) == "newyear"
    assert theme_for(dt.date(2027, 1, 20)) == "winter" and theme_for(dt.date(2026, 7, 4)) == "july4"
    assert theme_for(dt.date(2026, 10, 25)) == "halloween" and theme_for(dt.date(2026, 4, 10)) == "spring"
    for theme in PALETTES:
        for seed in range(30):
            g = art_grid(theme, seed)
            assert len(g) == 6 and all(len(r) == 22 for r in g) and len({c for r in g for c in r}) > 1
    charset.configure(white_board=True)
    try:
        assert lit("white") == 0 and lit("black") == 70
    finally:
        charset.configure()
    a = ArtPlugin(Settings(), None)
    assert asyncio.run(a.build()) != asyncio.run(a.build())                    # a new pattern each time
