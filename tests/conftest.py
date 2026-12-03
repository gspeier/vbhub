import os

# FastAPI's test client sends "Host: testserver"; allow it for tests only.
os.environ.setdefault("VBHUB_ALLOWED_HOSTS", "testserver")
# Tests never reach Wikipedia for daily facts; test_wikifacts.py turns it on with a fake.
os.environ.setdefault("VBHUB_FACTS_WIKI", "false")

import pytest


@pytest.fixture(autouse=True)
def _black_board_unless_a_test_says_otherwise():
    """create_app() sets the board's colour globally; start every test from a black board."""
    from vbhub import charset
    charset.configure(False, False)
    yield
    charset.configure(False, False)
