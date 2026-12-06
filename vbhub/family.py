"""Family posting: signed messages with house rules.

- Each post is signed on the bottom row in the poster's color ("■ -ALEX"), so the text gets 5 rows.
- Posts go up at normal priority and stay for limits.hold_seconds (default 10 min).
- Rate limits: limits.max_per_hour (default 4) and limits.min_gap_seconds (default 2 min).
- One waiting post per person: a new one replaces their own waiting post.
- During quiet hours posts wait for morning (urgent isn't available to posters).
- Optional limits.blocked_words: posts containing them are refused.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict, deque

from .access import Identity
from .render import RenderError, lr, render_lines, render_text
from .scheduler import PRIORITIES, Message


class PostRefused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def signed_grid(text: str, who: Identity, align: str = "center"):
    body = render_text(text, align=align, valign="middle", rows=5, strict=True)
    sig = render_lines([lr("", f"{{{who.color}}} -{who.name}")], rows=1).grid
    return body.grid + sig, body.warnings


class FamilyBoard:
    def __init__(self, scheduler, store, family, quiet):
        self.scheduler, self.store, self.family, self.quiet = scheduler, store, family, quiet
        self._sent: dict[str, deque] = defaultdict(deque)       # email -> post timestamps
        self._ids: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))

    def source(self, who: Identity) -> str:
        return f"family:{who.slug}"

    def preview(self, who: Identity, text: str, align: str):
        try:
            return signed_grid(text, who, align)
        except RenderError:
            raise PostRefused(422, "That's too long for the board. Try a shorter message.") from None

    def _check_rules(self, who: Identity, text: str) -> None:
        limits = self.family.get_limits()
        words = {w.lower() for w in limits.get("blocked_words", [])}
        if words and set(re.findall(r"[a-z']+", text.lower())) & words:
            raise PostRefused(422, "That message has a word the board doesn't allow.")
        if who.is_admin:
            return
        now, sent = time.time(), self._sent[who.email]
        while sent and now - sent[0] > 3600:
            sent.popleft()
        if sent and now - sent[-1] < float(limits["min_gap_seconds"]):
            wait = int(float(limits["min_gap_seconds"]) - (now - sent[-1])) + 1
            raise PostRefused(429, f"Give it {wait} more seconds before your next post.")
        if len(sent) >= int(limits["max_per_hour"]):
            mins = int((3600 - (now - sent[0])) / 60) + 1
            raise PostRefused(429, f"That's {limits['max_per_hour']} posts this hour. You can post again in {mins} min.")

    def post(self, who: Identity, text: str, align: str = "center") -> Message:
        if not text.strip():
            raise PostRefused(422, "Write something first.")
        self._check_rules(who, text)
        grid, _ = self.preview(who, text, align)
        limits = self.family.get_limits()
        msg = Message(grid=grid, priority=PRIORITIES["normal"], hold_seconds=float(limits["hold_seconds"]),
                      ttl_seconds=12 * 3600, key=f"family:{who.email}", source=self.source(who),
                      summary=re.sub(r"\{[a-z]+\}", "■", " ".join(text.split())).upper()[:120])
        self.scheduler.submit(msg)
        self._sent[who.email].append(time.time())
        self._ids[who.email].append(msg.id)
        return msg

    def cancel(self, who: Identity, msg_id: str) -> bool:
        mine = msg_id in self._ids[who.email] or any(        # or saved from before a restart
            m.id == msg_id and m.source == self.source(who) for m in self.scheduler.pending())
        if not mine:
            return False
        return self.scheduler.cancel(msg_id)

    def status_of(self, msg: Message) -> dict:
        cur = self.scheduler.current
        if cur and cur.id == msg.id:
            return {"state": "showing"}
        quiet = self.quiet and self.quiet.active() and not self.quiet.allows(msg)
        return {"state": "waiting", "position": self.scheduler.position(msg.id), "quiet": bool(quiet)}

    def me(self, who: Identity) -> dict:
        pending = {m.id: m for m in self.scheduler.pending() if m.source == self.source(who)}
        cur = self.scheduler.current
        posts = []
        for m in pending.values():
            posts.append({"id": m.id, "summary": m.summary, **self.status_of(m)})
        if cur and cur.source == self.source(who) and cur.id not in pending:
            posts.append({"id": cur.id, "summary": cur.summary, "state": "showing"})
        shown = self.store.history_by_source(self.source(who), 8) if self.store else []
        for h in shown:
            if not any(p["id"] == h["id"] for p in posts):
                posts.append({"id": h["id"], "summary": h["summary"], "state": "shown", "at": h["written_at"]})
        limits = self.family.get_limits()
        return {"name": who.name, "role": who.role, "color": who.color,
                "board": cur.grid if cur else None, "quiet": bool(self.quiet and self.quiet.active()),
                "limits": {k: limits[k] for k in ("hold_seconds", "max_per_hour", "min_gap_seconds")},
                "posts": posts}
