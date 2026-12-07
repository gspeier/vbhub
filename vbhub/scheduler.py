"""The single writer. Everything that wants the board goes through here.

Rules:
- Highest priority pending message goes next (ties: oldest first).
- At most one write per `min_interval` seconds.
- A message with hold_seconds stays up until the hold expires, unless a message of
  equal or higher priority arrives.
- Messages with a ttl expire from the queue if they can't be shown in time.
- Messages with the same `key` replace each other in the queue (plugins use this so
  a stale weather update never piles up behind a fresh one).
- Messages from people and other systems (not the hub's own sources) are saved in the store while
  they wait, so a restart doesn't lose them: a message sent during quiet hours still goes up in the
  morning after a power cut or an update. Quiet hours keep only the newest from each sender, and
  anything older than a day is dropped.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
import uuid
from dataclasses import dataclass, field

from . import animations, effects
from .render import Grid, grid_to_text

log = logging.getLogger("vbhub.scheduler")

PRIORITIES = {"low": 10, "normal": 50, "high": 90, "urgent": 100}
_seq = itertools.count()
SAVED_KEY = "scheduler:waiting"
SAVED_MAX_AGE = 24 * 3600            # a message that waited longer than a day is no longer news
_OWN_SOURCES = ("plugin:", "quiet:", "web:")   # the hub rebuilds these itself; never worth saving


def parse_priority(p) -> int:
    if isinstance(p, int):
        return p
    s = str(p).strip().lower()
    if s in PRIORITIES:
        return PRIORITIES[s]
    try:
        return int(s)
    except ValueError:
        raise ValueError(f"priority must be an integer or one of {list(PRIORITIES)}") from None


@dataclass
class Message:
    grid: Grid
    priority: int = PRIORITIES["normal"]
    hold_seconds: float = 0.0
    ttl_seconds: float | None = None
    key: str | None = None
    source: str = "api"
    summary: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created_at: float = field(default_factory=time.time)
    seq: int = field(default_factory=lambda: next(_seq))
    attempts: int = 0
    written_at: float | None = None
    # Effects: optional animated transition for the final grid, and frames shown first.
    transition: dict | None = None
    frames: list = field(default_factory=list)   # [(grid, transition | None), ...]
    frame_gap: float = 8.0
    animation: str | None = None                 # see animations.py: slot_machine, confetti, ...
    # While held, block only messages below this priority (default: this message's priority).
    hold_priority: int | None = None
    bypass_quiet: bool = False

    def __post_init__(self):
        if not self.summary:
            self.summary = grid_to_text(self.grid)[:120]

    @property
    def expires_at(self) -> float | None:
        return self.created_at + self.ttl_seconds if self.ttl_seconds else None

    @property
    def hold_until(self) -> float | None:
        if self.written_at is None or not self.hold_seconds:
            return None
        return self.written_at + self.hold_seconds

    @property
    def saved(self) -> bool:
        """From a person or another system, so worth keeping across a restart."""
        return self.key != "rotation" and not self.source.startswith(_OWN_SOURCES)

    def to_saved(self) -> dict:
        return {k: getattr(self, k) for k in (
            "grid", "priority", "hold_seconds", "ttl_seconds", "key", "source", "summary", "id", "created_at",
            "transition", "animation", "hold_priority", "bypass_quiet")}

    def to_dict(self, include_grid: bool = False) -> dict:
        d = dict(id=self.id, priority=self.priority, source=self.source, key=self.key,
                 summary=self.summary, hold_seconds=self.hold_seconds, ttl_seconds=self.ttl_seconds,
                 created_at=self.created_at, written_at=self.written_at, hold_until=self.hold_until)
        if include_grid:
            d["grid"] = self.grid
        return d


class Scheduler:
    def __init__(self, driver, store=None, min_interval: float = 15.0, max_attempts: int = 3):
        self.driver = driver
        self.store = store
        self.min_interval = min_interval
        self.max_attempts = max_attempts
        self.current: Message | None = None
        self.last_write_at: float = 0.0
        self.last_error: str | None = None
        self._pending: list[Message] = []
        self._wake = asyncio.Event()
        self.quiet = None  # QuietHours, set by the app
        self._saved_ids: list[str] = []

    # ---- saving what's waiting --------------------------------------------
    def restore(self, now: float | None = None) -> int:
        """Put back the messages that were waiting when the hub stopped. Returns how many."""
        if not self.store:
            return 0
        now = now or time.time()
        back = 0
        for d in self.store.kv_get(SAVED_KEY, []) or []:
            try:
                msg = Message(**d)
            except TypeError:
                continue
            if now - msg.created_at > SAVED_MAX_AGE or (msg.expires_at and now > msg.expires_at):
                continue
            if any(m.id == msg.id for m in self._pending):
                continue
            self._pending.append(msg)
            back += 1
        if back:
            log.info("put back %d message(s) that were waiting before the restart", back)
            self._wake.set()
        self._save()
        return back

    def _save(self) -> None:
        if not self.store:
            return
        keep = [m for m in sorted(self._pending, key=lambda m: m.seq) if m.saved]
        ids = [m.id for m in keep]
        if ids == self._saved_ids:
            return
        try:
            self.store.kv_set(SAVED_KEY, [m.to_saved() for m in keep])
            self._saved_ids = ids
        except Exception:   # saving is a safety net; the queue still works without it
            log.exception("couldn't save the waiting messages")

    def _quiet_holds(self, msg: Message) -> bool:
        return bool(self.quiet and self.quiet.active() and not self.quiet.allows(msg))

    # ---- queue management -------------------------------------------------
    def submit(self, msg: Message) -> Message:
        if msg.saved and self._quiet_holds(msg):
            # Overnight, only the newest from each sender waits for morning, not a backlog.
            self._pending = [m for m in self._pending
                             if not (m.source == msg.source and m.saved and self._quiet_holds(m))]
        if msg.key:
            for old in self._pending:
                # Don't let a routine update erase a celebration that hasn't played yet.
                if old.key == msg.key and old.frames and not msg.frames:
                    msg.frames, msg.frame_gap = old.frames, old.frame_gap
                    msg.priority = max(msg.priority, old.priority)
                if old.key == msg.key and old.animation and not msg.animation:
                    msg.animation = old.animation
                    msg.priority = max(msg.priority, old.priority)
            self._pending = [m for m in self._pending if m.key != msg.key]
        self._pending.append(msg)
        self._save()
        self._wake.set()
        return msg

    def pending(self) -> list[Message]:
        self._purge(time.time())
        return sorted(self._pending, key=lambda m: (-m.priority, m.seq))

    def position(self, msg_id: str) -> int | None:
        for i, m in enumerate(self.pending()):
            if m.id == msg_id:
                return i + 1
        return None

    def cancel(self, msg_id: str) -> bool:
        before = len(self._pending)
        self._pending = [m for m in self._pending if m.id != msg_id]
        self._save()
        return len(self._pending) < before

    def clear(self) -> int:
        n = len(self._pending)
        self._pending = []
        self._save()
        return n

    def release_hold(self) -> None:
        """Let the next queued message go up now, regardless of the current hold."""
        if self.current:
            self.current.hold_seconds = 0
        self._wake.set()

    def _purge(self, now: float) -> None:
        keep = []
        for m in self._pending:
            if m.expires_at and now > m.expires_at:
                log.info("dropping expired message %s (%s)", m.id, m.source)
            else:
                keep.append(m)
        if len(keep) < len(self._pending):
            self._pending = keep
            self._save()

    def _held(self, now: float) -> bool:
        return bool(self.current and self.current.hold_until and now < self.current.hold_until)

    def _blocks(self, cand: Message, now: float) -> bool:
        if not self._held(now):
            return False
        floor = self.current.hold_priority if self.current.hold_priority is not None else self.current.priority
        return cand.priority < floor

    # ---- main loop --------------------------------------------------------
    async def run(self) -> None:
        log.info("scheduler started (driver=%s, min_interval=%ss)", self.driver.name, self.min_interval)
        while True:
            self._wake.clear()
            now = time.time()
            queue = self.pending()
            if queue and self.quiet and self.quiet.active():
                allowed = [m for m in queue if self.quiet.allows(m)]
                if len(allowed) < len(queue) and not allowed:
                    queue, wait_override = [], 60.0   # re-check periodically; held items wait for morning
                else:
                    queue, wait_override = allowed, None
            else:
                wait_override = None
            wait: float | None = wait_override
            if queue:
                cand = queue[0]
                gap = self.min_interval - (now - self.last_write_at)
                if gap > 0:
                    wait = gap
                elif self._blocks(cand, now):
                    wait = self.current.hold_until - now
                else:
                    self._pending.remove(cand)
                    await self._write(cand)
                    self._save()
                    continue
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass

    async def _write(self, msg: Message) -> None:
        msg.attempts += 1
        animation = animations.choose(msg)
        if self.current and msg.grid == self.current.grid and not msg.frames and not animation:
            # Same picture already on the board: adopt the new metadata, skip the flaps.
            msg.written_at = time.time()
            self.current = msg
            return
        # Frames are extra writes: only on a connection that can take them quickly (not the cloud).
        animates = getattr(self.driver, "animates", True)
        before = self.current.grid if self.current else None
        anim = animations.frames_for(animation, msg.grid, before) if animates else []
        try:
            for frame_grid, frame_transition in (msg.frames if animates else []):
                await self.driver.write(frame_grid, frame_transition)
                await asyncio.sleep(msg.frame_gap)
            for frame_grid in anim:
                await self.driver.write(frame_grid, None)
                await asyncio.sleep(animations.gap())
            await self.driver.write(msg.grid, effects.for_message(msg))
        except Exception as e:  # noqa: BLE001
            from .redact import redact
            self.last_error = redact(f"{type(e).__name__}: {e}")
            self.last_write_at = time.time()  # back off one interval before retrying
            log.error("write failed for %s (attempt %d): %s", msg.id, msg.attempts, self.last_error)
            if msg.attempts < self.max_attempts:
                self._pending.append(msg)
            return
        msg.written_at = time.time()
        self.last_write_at = msg.written_at
        self.last_error = None
        self.current = msg
        log.info("wrote %s from %s (p%d): %s", msg.id, msg.source, msg.priority, msg.summary)
        if self.store:
            try:
                await asyncio.to_thread(self.store.record, msg)
            except Exception:  # noqa: BLE001
                log.exception("failed to record history")

    def status(self) -> dict:
        now = time.time()
        return dict(
            driver=self.driver.name,
            current=self.current.to_dict(include_grid=True) if self.current else None,
            held=self._held(now),
            pending=[m.to_dict() for m in self.pending()],
            last_write_at=self.last_write_at or None,
            next_write_possible_in=max(0.0, self.min_interval - (now - self.last_write_at)),
            last_error=self.last_error,
            quiet=self.quiet.status() if self.quiet else None,
        )
