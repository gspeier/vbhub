import logging

from vbhub.monitor import Health
from vbhub.redact import RedactFilter, redact

SECRET = "https://calendar.google.com/calendar/ical/family123%40group.calendar.google.com/private-0123456789abcdef/basic.ics"


def test_redact_urls_and_keys():
    out = redact(f"Client error '404 Not Found' for url '{SECRET}'")
    assert "private-0123456789abcdef" not in out and "https://calendar.google.com/…" in out
    assert redact("GET https://finnhub.io/api/v1/quote?symbol=SPY&token=abc123") == "GET https://finnhub.io/…"
    assert redact("password=hunter2 token=xyz") == "password=… token=…"


def test_health_errors_are_redacted():
    h = Health(fail_threshold=1)
    h.fail("calendar", f"HTTPStatusError: 404 for url '{SECRET}'")
    assert "private-" not in h.summary()["calendar"]["last_error"]


def test_log_records_and_tracebacks_are_redacted(caplog):
    log = logging.getLogger("vbhub.test")
    log.addFilter(RedactFilter())
    with caplog.at_level(logging.INFO):
        log.info("fetching %s", SECRET)
        try:
            raise RuntimeError(f"failed for url {SECRET}")
        except RuntimeError:
            log.exception("calendar failed")
    text = caplog.text + "".join(r.exc_text or "" for r in caplog.records)
    assert "private-0123456789abcdef" not in text and "calendar.google.com/…" in text
