import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.dadjoke import DadJokePlugin, split_joke
from vbhub.plugins.feeds import GoodNewsPlugin
from vbhub.plugins.homeassistant import HomeAssistantPlugin, parse_alerts, parse_pairs, show_state
from vbhub.plugins.movies import movies_grid, opening
from vbhub.plugins.planes import nearest, plane_grid
from vbhub.plugins.releases import ReleasesPlugin, pick, release_grid, when_text
from vbhub.plugins.tours import ToursPlugin, news_grid, parse_events, tour_grid
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

TODAY = dt.date(2026, 12, 3)


def test_release_picking_and_dates():
    groups = [
        {"id": "a", "title": "Cutouts", "primary-type": "Album", "first-release-date": "2026-11-21"},
        {"id": "b", "title": "Old", "primary-type": "Album", "first-release-date": "2019-05-01"},
        {"id": "c", "title": "Live at X", "primary-type": "Album", "secondary-types": ["Live"],
         "first-release-date": "2026-12-01"},
        {"id": "d", "title": "Next One", "primary-type": "Album", "first-release-date": "2027-03"},
        {"id": "e", "title": "Bootleg", "primary-type": "Other", "first-release-date": "2026-12-01"},
    ]
    got = pick(groups, "The Smile", TODAY, 30)
    assert [g["id"] for g in got] == ["a", "d"]
    assert when_text(dt.date(2026, 12, 4), "day", TODAY) == "OUT FRI DEC 4"
    assert when_text(dt.date(2026, 11, 21), "day", TODAY) == "OUT SINCE SAT NOV 21"
    assert when_text(dt.date(2027, 3, 1), "month", TODAY) == "DUE MAR 2027"
    out = grid_to_text(release_grid(got[0], TODAY))
    assert "NEW MUSIC" in out and "THE SMILE" in out and "CUTOUTS" in out and "ALBUM" in out


def test_new_release_announces_once_and_not_on_first_look(monkeypatch):
    monkeypatch.setenv("VBHUB_MUSIC_ARTISTS", "The Smile")
    p = ReleasesPlugin(Settings(plugins=["releases"]), None, Store(":memory:"))
    items = [{"id": "a", "artist": "THE SMILE", "title": "CUTOUTS", "kind": "ALBUM", "date": "2026-11-21",
              "precision": "day"}]

    async def fake():
        return items
    p.releases = fake
    p._today = lambda: TODAY
    assert asyncio.run(p.watch()) is None
    items.append({"id": "b", "artist": "THE SMILE", "title": "NEXT", "kind": "SINGLE", "date": "2026-12-12",
                  "precision": "day"})
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and m.animation == "slot_machine" and "NEXT" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None


def tm_event(eid, day, city, cc):
    return {"id": eid, "dates": {"start": {"localDate": day}},
            "_embedded": {"venues": [{"city": {"name": city}, "country": {"countryCode": cc}}]}}


def test_tour_screens():
    data = {"_embedded": {"events": [tm_event("2", "2027-06-05", "Paris", "FR"), tm_event("1", "2027-06-03", "London", "GB"),
                                     tm_event("1b", "2027-06-03", "London", "GB")] +
            [tm_event(str(i), f"2027-07-{i:02d}", "Berlin", "DE") for i in range(10, 14)]}}
    shows = parse_events(data)
    assert [s["city"] for s in shows[:2]] == ["LONDON", "PARIS"] and len(shows) == 6
    out = to_ascii(tour_grid("Radiohead", shows))
    assert "RADIOHEAD ON TOUR" in out and "JUN  3 LONDON GB" in out and "+ 2 MORE" in out
    assert "2 NEW DATES" in grid_to_text(news_grid("Radiohead", shows[:2]))


def test_tour_news_after_first_look(monkeypatch):
    monkeypatch.setenv("VBHUB_TOUR_ARTISTS", "Radiohead")
    monkeypatch.setenv("VBHUB_TICKETMASTER_KEY", "k")
    p = ToursPlugin(Settings(plugins=["tours"]), None, Store(":memory:"))
    shows = [{"id": "1", "date": "2027-06-03", "city": "LONDON", "country": "GB"}]

    async def fake(name):
        return list(shows)
    p.shows = fake
    assert asyncio.run(p.watch()) is None
    shows.append({"id": "2", "date": "2027-06-05", "city": "PARIS", "country": "FR"})
    m = asyncio.run(p.watch())
    assert m and "1 NEW DATE" in grid_to_text(m.grid) and "PARIS" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None


def test_movies():
    results = [{"title": "Big Movie", "release_date": "2026-12-05", "popularity": 90},
               {"title": "Small Movie", "release_date": "2026-12-05", "popularity": 10},
               {"title": "Old Movie", "release_date": "2026-10-01", "popularity": 99}]
    day, titles = opening(results, TODAY)
    assert day == dt.date(2026, 12, 5) and titles == ["BIG MOVIE", "SMALL MOVIE"]
    assert "OPENING FRI DEC 4" in grid_to_text(movies_grid("OPENING FRI DEC 4", titles))


def test_dad_joke_setup_then_punchline():
    assert split_joke("Why did the scarecrow win an award? Because he was outstanding in his field.") == \
        ("Why did the scarecrow win an award?", "Because he was outstanding in his field.")
    assert split_joke("I'm reading a book on anti-gravity.")[1] is None
    p = DadJokePlugin(Settings(plugins=["dadjoke"]), None, Store(":memory:"))
    jokes = iter([{"id": "x", "joke": "Why did the scarecrow win an award? Because he was outstanding in his field."},
                  {"id": "x", "joke": "Why did the scarecrow win an award? Because he was outstanding in his field."},
                  {"id": "y", "joke": "What do you call a fake noodle? An impasta."}])

    async def fake(url, params=None, ttl=0, headers=None):
        return next(jokes)
    p.fetch_json = fake
    first = grid_to_text(asyncio.run(p.build()))
    assert "DAD JOKE" in first and "SCARECROW" in first
    assert "OUTSTANDING" in grid_to_text(p.follow_up()) and p.follow_up() is None
    assert "IMPASTA" not in grid_to_text(asyncio.run(p.build()))     # repeat skipped, next joke's setup
    assert "IMPASTA" in grid_to_text(p.follow_up())


def test_good_news_skips_shown_and_filler():
    p = GoodNewsPlugin(Settings(plugins=["goodnews"]), None, Store(":memory:"))
    now = dt.datetime.now(dt.timezone.utc)

    async def fake():
        return [{"title": "Good News in History, December 3", "link": "h", "when": now},
                {"title": "Volunteers plant a million trees", "link": "a", "when": now},
                {"title": "Town builds free library", "link": "b", "when": now}]
    p.items = fake
    a, b, c = (grid_to_text(asyncio.run(p.build())) for _ in range(3))
    assert "GOOD NEWS" in a and "TREES" in a and "LIBRARY" in b and "TREES" in c and "HISTORY" not in a + b + c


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
