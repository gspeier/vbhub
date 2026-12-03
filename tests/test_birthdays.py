import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from vbhub.config import Settings
from vbhub.plugins.birthdays import (
    BirthdaysPlugin,
    NextMonthBirthdaysPlugin,
    header,
    month_span,
    row,
)
from vbhub.render import grid_to_text, to_ascii
from vbhub.store import Store

TZ = ZoneInfo("America/Chicago")


def bday(uid, date, name, desc=""):
    return (f"BEGIN:VEVENT\nUID:{uid}\nDTSTART;VALUE=DATE:{date}\nSUMMARY:{name}\n"
            + (f"DESCRIPTION:{desc}\n" if desc else "") + "RRULE:FREQ=YEARLY\nEND:VEVENT\n")


ICS = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:test\n"
       + bday("g", "20261204", "Owen Parker's Birthday #birthday")
       + bday("j", "20261219", "Lena Ortiz's Birthday #birthday")
       + bday("w", "20270201", "Noah's Birthday #birthday", "born 2011")
       + bday("m", "20270101", "Grandpa's Birthday #birthday")
       + bday("x", "20270102", "Secret #birthday #private")
       + bday("a", "20270601", "Pat & Jordan anniversary #anniversary")
       + "".join(bday(f"mar{i}", f"202703{d:02d}", f"{n}'s Birthday #birthday")
                 for i, (d, n) in enumerate([(9, "Maya Patel"), (16, "Ben Carter"), (16, "Ian Brooks"),
                                             (18, "Ruth Gold"), (23, "Ana Silva"), (27, "Zoe Hart")]))
       + "END:VCALENDAR\n")


def fake(cls, now):
    class F(cls):
        def _now(self):
            return now

        async def _texts(self):
            return [ICS]
    return F(Settings(tz="America/Chicago"), None, Store(":memory:"))


def at(y, m, d):
    return dt.datetime(y, m, d, 12, tzinfo=TZ)


def b(p):
    return asyncio.run(p.build())


def rows(g):
    return [r[1:-1] for r in to_ascii(g).splitlines()[1:-1]]      # drop the frame to_ascii draws


def test_this_month_lists_in_order_and_marks_today():
    g = b(fake(BirthdaysPlugin, at(2026, 12, 4)))
    t = rows(g)
    assert "DECEMBER BIRTHDAYS" in t[0]
    assert t[1].rstrip().endswith("4 OWEN PARKER") and t[2].rstrip().endswith("19 LENA ORTIZ")
    assert g[1][0] == 68                                        # violet tile: it's Owen's birthday today
    assert g[2][0] == 0


def test_next_month_rolls_into_the_new_year_and_hides_private():
    t = to_ascii(b(fake(NextMonthBirthdaysPlugin, at(2026, 12, 3))))
    assert "JANUARY BIRTHDAYS" in t and "GRANDPA" in t and "SECRET" not in t


def test_age_from_birth_year():
    line = rows(b(fake(BirthdaysPlugin, at(2027, 2, 10))))[1]
    assert "NOAH" in line and line.rstrip().endswith("16")


def test_pages_when_more_than_five():
    p = fake(BirthdaysPlugin, at(2027, 3, 1))
    one, two = grid_to_text(b(p)), grid_to_text(b(p))
    assert "MARCH BIRTHDAYS 1/2" in one and "MAYA PATEL" in one and "ANA SILVA" in one
    assert "MARCH BIRTHDAYS 2/2" in two and "ZOE HART" in two
    assert "1/2" in grid_to_text(b(p))                          # back to the first page


def test_empty_month_and_anniversaries_skipped():
    assert b(fake(BirthdaysPlugin, at(2027, 6, 5))) is None    # only an anniversary in June


def test_helpers():
    assert month_span(dt.date(2026, 12, 3), 1) == (dt.date(2027, 1, 1), dt.date(2027, 2, 1))
    assert month_span(dt.date(2026, 11, 30), 1) == (dt.date(2026, 12, 1), dt.date(2027, 1, 1))
    assert "{violet}" in header("DECEMBER", 1, 1)
    assert header("SEPTEMBER", 1, 2) == "SEPTEMBER BIRTHDAYS 1/2"   # too long for the tiles
    from vbhub.render import cell_len
    assert cell_len(row(28, "A VERY LONG NAME INDEED HERE", 55, True)) == 22
    assert cell_len(row(4, "OWEN PARKER", None, False)) == 22


def test_rotation_and_plugin_turns_survive_a_restart(tmp_path):
    from vbhub.rotation import Rotator
    db = str(tmp_path / "hub.db")
    p = fake(BirthdaysPlugin, at(2027, 3, 1))
    p.store = Store(db)
    assert "1/2" in grid_to_text(b(p))
    again = fake(BirthdaysPlugin, at(2027, 3, 1))
    again.store = Store(db)                                     # the hub restarted
    assert "2/2" in grid_to_text(b(again))

    class Sched:
        current = None

        def submit(self, m):
            self.last = m

    class Named(BirthdaysPlugin):
        def __init__(self, name):
            self.name, self._turn, self.store = name, None, None

        async def build(self):
            return self.name.upper()

    plugins = {n: Named(n) for n in ("weather", "facts", "quote")}
    store = Store(db)
    r = Rotator(Settings(tz="America/Chicago"), Sched(), plugins, store=store)
    r.config = {"blocks": [], "default": ["weather", "facts", "quote"]}
    assert asyncio.run(r.step()) == "weather"
    r2 = Rotator(Settings(tz="America/Chicago"), Sched(), plugins, store=Store(db))
    r2.config = r.config
    assert asyncio.run(r2.step()) == "facts"                    # picks up after weather, not back at the top


def test_rotation_forecasts_what_comes_next():
    from vbhub.rotation import Rotator

    class Named:
        rotation = True

        def __init__(self, name):
            self.name = name

        async def build(self):
            return self.name.upper()

    class Sched:
        current = None

        def submit(self, m):
            pass

    plugins = {n: Named(n) for n in ("weather", "facts", "quote")}
    r = Rotator(Settings(tz="America/Chicago"), Sched(), plugins)
    r.config = {"blocks": [], "default": ["weather", "facts", "quote"]}
    now = dt.datetime(2026, 12, 3, 11, 0, tzinfo=TZ)
    up = r.upcoming(4, now)
    assert [u["name"] for u in up] == ["weather", "facts", "quote", "weather"]
    assert up[1]["at"] - up[0]["at"] == r.dwell
    asyncio.run(r.step())                                           # weather shown
    assert [u["name"] for u in r.upcoming(2)] == ["facts", "quote"]
    from vbhub.quiet import QuietHours
    r.quiet, r.last_step_at = QuietHours((dt.time(11, 4), dt.time(7)), TZ), None
    assert [u["name"] for u in r.upcoming(5, now)] == ["facts", "quote", "quiet"]     # 11:00, 11:02:30, then quiet
    r.paused = True
    assert r.upcoming(3, now) == []
