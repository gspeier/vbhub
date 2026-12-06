import os

# FastAPI's test client sends "Host: testserver"; allow it for tests only.
os.environ.setdefault("VBHUB_ALLOWED_HOSTS", "testserver")
# Tests never reach Wikipedia for daily facts; test_facts.py turns it on with a fake.
os.environ.setdefault("VBHUB_FACTS_WIKI", "false")
# The hub's own quiet hours (10 p.m. to 7 a.m.) would hold the API tests' messages when the suite runs
# at night; tests that are about quiet hours set their own.
os.environ.setdefault("VBHUB_QUIET_HOURS", "")

import pytest


@pytest.fixture(autouse=True)
def _black_board_unless_a_test_says_otherwise():
    """create_app() sets the board's colour globally; start every test from a black board."""
    from vbhub import charset
    charset.configure(False, False)
    yield
    charset.configure(False, False)


@pytest.fixture(autouse=True)
def _golden_screens(request, monkeypatch):
    """Off unless VBHUB_GOLDEN=record|check; see tests/golden.py."""
    import golden
    if not golden.MODE:
        yield
        return
    sink: list = []
    golden.install(monkeypatch, sink, request.module)
    yield
    golden.finish(request.node.name, sink)      # by test name, so tests can move between files
