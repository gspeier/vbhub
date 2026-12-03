"""Keep secrets out of logs, the panel, and phone alerts.

Secret-bearing URLs (the calendar's private iCal address, API keys in query strings) are
reduced to scheme + host, e.g. "https://calendar.google.com/…". Errors stay useful for
debugging ("calendar.google.com returned 404") without carrying the secret.
"""
from __future__ import annotations

import logging
import re
import traceback

URL = re.compile(r"https?://[^\s'\"<>()]+")
KEYLIKE = re.compile(r"(?i)\b(token|key|secret|password|apikey|api_key)=([^\s&'\"]+)")


def redact(text: str) -> str:
    if not text:
        return text
    text = URL.sub(lambda m: re.match(r"https?://[^/?#]+", m.group(0)).group(0) + "/…", text)
    return KEYLIKE.sub(lambda m: f"{m.group(1)}=…", text)


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)).rstrip())
            record.exc_info = None
        return True


def install_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for h in logging.getLogger().handlers:
        h.addFilter(RedactFilter())
    # These log every request URL at INFO; the calendar URL itself is the secret.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
