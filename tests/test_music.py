"""New releases and tour dates."""
import asyncio
import datetime as dt

from vbhub.config import Settings
from vbhub.plugins.releases import ReleasesPlugin, pick, release_grid, when_text
from vbhub.plugins.tours import ToursPlugin, news_grid, parse_events, tour_grid
from vbhub.render import grid_to_text, to_ascii
from vbhub.scheduler import Message
from vbhub.store import Store

TODAY = dt.date(2026, 12, 3)


def tm_event(eid, day, city, cc):
    return {"id": eid, "dates": {"start": {"localDate": day}},
            "_embedded": {"venues": [{"city": {"name": city}, "country": {"countryCode": cc}}]}}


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
    p.today = lambda: TODAY
    assert asyncio.run(p.watch()) is None
    items.append({"id": "b", "artist": "THE SMILE", "title": "NEXT", "kind": "SINGLE", "date": "2026-12-12",
                  "precision": "day"})
    m = asyncio.run(p.watch())
    assert isinstance(m, Message) and m.animation == "slot_machine" and "NEXT" in grid_to_text(m.grid)
    assert asyncio.run(p.watch()) is None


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
