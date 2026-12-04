"""SQLite: history of what was actually written to the board (kept VBHUB_HISTORY_DAYS), and each
source's small bits of memory (what it showed last, whose turn it is)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

PRUNE_EVERY = 500                       # writes between clean-ups of old history


class Store:
    def __init__(self, path: str = "vbhub.db", history_days: float = 90):
        self.history_days = history_days    # 0 keeps everything
        self._writes = 0
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS history ("
            " id TEXT, written_at REAL, source TEXT, priority INTEGER, summary TEXT, grid TEXT)"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
        self._db.execute("CREATE INDEX IF NOT EXISTS history_when ON history (written_at)")
        self._db.commit()
        self.prune()

    def prune(self, now: float | None = None) -> int:
        """Forget board history older than history_days. Returns how many writes were dropped."""
        if not self.history_days:
            return 0
        cutoff = (now or time.time()) - self.history_days * 86400
        with self._lock:
            n = self._db.execute("DELETE FROM history WHERE written_at < ?", (cutoff,)).rowcount
            self._db.commit()
        return n

    def kv_get(self, key: str, default=None):
        with self._lock:
            row = self._db.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def kv_set(self, key: str, value) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, json.dumps(value)))
            self._db.commit()

    def record(self, msg) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO history VALUES (?,?,?,?,?,?)",
                (msg.id, msg.written_at, msg.source, msg.priority, msg.summary, json.dumps(msg.grid)),
            )
            self._db.commit()
            self._writes += 1
        if self._writes % PRUNE_EVERY == 0:
            self.prune()

    def history_by_source(self, source: str, limit: int = 10) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, written_at, summary FROM history WHERE source = ? ORDER BY written_at DESC LIMIT ?",
                (source, limit)).fetchall()
        return [dict(id=r[0], written_at=r[1], summary=r[2]) for r in rows]

    def history(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, written_at, source, priority, summary, grid FROM history"
                " ORDER BY written_at DESC LIMIT ?", (limit,),
            ).fetchall()
        return [dict(id=r[0], written_at=r[1], source=r[2], priority=r[3], summary=r[4],
                     grid=json.loads(r[5])) for r in rows]
