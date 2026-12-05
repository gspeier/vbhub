"""Settings: declared once, read with their types, and a bad one never takes the whole hub down."""
import datetime as dt
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vbhub import docs, options
from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.fmt import USER_AGENT
from vbhub.options import Opt, SettingError
from vbhub.scheduler import Message
from vbhub.store import Store

SRC = Path(__file__).resolve().parent.parent / "vbhub"


def test_values_come_back_typed_and_bad_ones_name_the_setting():
    assert Opt("x", 7).parse("12") == 12 and Opt("x", 7).parse(None) == 7 and Opt("x", 7).parse("  ") == 7
    assert Opt("x", False).parse("yes") is True and Opt("x", True).parse("off") is False
    assert Opt("x", []).parse("a, b,,c ") == ["a", "b", "c"]
    assert Opt("x", (14, 56), kind="range").parse("7-21") == (7, 21)
    assert Opt("x", "22:00-07:00", kind="window", blank="").parse("") == ""
    assert Opt("x", "long", choices=("long", "all")).parse("ALL") == "all"
    for opt, raw, says in [(Opt("flights_nights", 7), "seven", "whole number"),
                           (Opt("x", True), "maybe", "true or false"),
                           (Opt("x", "a", choices=("a", "b")), "c", "one of a, b"),
                           (Opt("x", 5, low=1, high=5), "9", "between 1 and 5"),
                           (Opt("x", (1, 2), kind="range"), "9-3", "bigger"),
                           (Opt("quiet_hours", "", kind="window"), "22-7", "22:00-07:00")]:
        with pytest.raises(SettingError, match=says) as e:
            opt.parse(raw)
        assert opt.env in str(e.value)                          # the message names the setting


def test_a_bad_source_setting_turns_off_only_that_source(monkeypatch):
    monkeypatch.setenv("VBHUB_FLIGHTS_NIGHTS", "seven")
    monkeypatch.setenv("VBHUB_SERPAPI_KEY", "k")
    app = create_app(Settings(driver="virtual", plugins=["quote", "flights", "nosuch"]), driver=VirtualDriver(echo=False),
                     store=Store(":memory:"), background=False)
    assert list(app.state.plugins) == ["quote"]                 # the hub started, with what it could
    with TestClient(app) as c:
        listed = {p["name"]: p for p in c.get("/plugins").json()}
        assert "VBHUB_FLIGHTS_NIGHTS='seven'" in listed["flights"]["off_because"]
        assert "VBHUB_PLUGINS" in listed["nosuch"]["off_because"]
        assert {"flights", "nosuch"} <= set(c.get("/health").json()["problems"])
        assert c.get("/status").json()["titles"] == {"quote": "Quote of the day"}


def test_a_bad_hub_setting_falls_back_to_its_default(monkeypatch):
    monkeypatch.setenv("VBHUB_MIN_INTERVAL", "fast")
    monkeypatch.setenv("VBHUB_PLUGINS", "quote")
    s = Settings.from_env(env_file=None)
    assert s.min_interval == 15.0 and s.plugins == ["quote"]
    assert "VBHUB_MIN_INTERVAL='fast'" in s.problems[0] and "using 15" in s.problems[0]


def test_every_setting_the_code_reads_is_declared():
    reads = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        reads |= set(re.findall(r'(?:self|settings|Settings|options)\.get\("([a-z0-9_]+)"\)', text))
        reads |= set(re.findall(r'\bg\("([a-z0-9_]+)"\)', text))
        if path.name not in ("options.py", "config.py", "cli.py"):
            assert not re.search(r'environ(?:\.get)?\(["\']VBHUB_', text), f"{path.name} reads VBHUB_ settings directly"
    missing = sorted(r for r in reads if r not in options.registry())
    assert reads and not missing, missing


def test_docs_are_made_from_the_code():
    assert docs.main(["--check"]) == 0, "run: python -m vbhub.docs"
    text = docs.env_example()
    for o in options.registry().values():
        assert o.env + "=" in text                              # every setting is in .env.example
    assert "VBHUB_SERPAPI_KEY=\n" in text and "VBHUB_TOKEN=\n" in text   # secrets never get an example value


def test_board_history_is_kept_for_history_days(tmp_path):
    store = Store(str(tmp_path / "hub.db"), history_days=1)
    for age in (3 * 86400, 60):
        m = Message(grid=[[0] * 22 for _ in range(6)], source="test")
        m.written_at = time.time() - age
        store.record(m)
    assert store.prune() == 1 and len(store.history()) == 1
    assert Store(str(tmp_path / "keep.db"), history_days=0).prune() == 0     # 0 keeps everything


def test_one_user_agent_with_a_contact_address():
    assert USER_AGENT.startswith("vbhub/") and "https://github.com/" in USER_AGENT
    for path in (SRC / "plugins").glob("*.py"):
        assert '"User-Agent":' not in path.read_text(), f"{path.name} sets its own User-Agent"


def test_screen_sets_and_turns(tmp_path):
    from vbhub.plugins.base import Plugin, Screens, to_grid
    s = Screens("A", None, "B")
    assert list(s) == ["A", "B"] and to_grid(s)[0] == to_grid("A")[0]

    class P(Plugin):
        name = "p"
    p = P(Settings(), None, Store(str(tmp_path / "t.db")))
    assert p.now().tzinfo is not None and p.today() == p.now().date()
    assert isinstance(p.now(), dt.datetime)
