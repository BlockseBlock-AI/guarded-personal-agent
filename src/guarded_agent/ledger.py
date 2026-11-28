"""Durable record of what has been executed and what is waiting for approval.

SQLite, because it ships with Python and survives a crash between "charge the
card" and "tell the model it worked". The decision log is a separate
append-only JSONL file so it can be read with nothing but a text editor.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable

Clock = Callable[[], datetime]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    action_key TEXT PRIMARY KEY,
    tool       TEXT NOT NULL,
    args       TEXT NOT NULL,
    result     TEXT NOT NULL,
    day        TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_key  TEXT NOT NULL,
    tool        TEXT NOT NULL,
    summary     TEXT NOT NULL,
    reason      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    consumed    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    resolved_at TEXT
);
"""


class Ledger:
    def __init__(self, path: Path, clock: Clock = datetime.now) -> None:
        # The gateway runs one action at a time under its own lock, so sharing the connection
        # with worker threads (the MCP server uses them) is safe.
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._clock = clock

    def close(self) -> None:
        self._db.close()

    # Executions: the idempotency record.

    def find_execution(self, action_key: str) -> Any | None:
        row = self._db.execute("SELECT result FROM executions WHERE action_key = ?", (action_key,)).fetchone()
        return json.loads(row["result"]) if row else None

    def record_execution(self, action_key: str, tool: str, args: dict[str, Any], result: Any) -> None:
        now = self._clock()
        with self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO executions VALUES (?, ?, ?, ?, ?, ?)",
                (action_key, tool, json.dumps(args), json.dumps(result), now.date().isoformat(), now.isoformat()),
            )

    def spent_on(self, day: date) -> Decimal:
        rows = self._db.execute(
            "SELECT args FROM executions WHERE tool = 'payment_create' AND day = ?", (day.isoformat(),)
        ).fetchall()
        return sum((Decimal(json.loads(r["args"])["amount_inr"]) for r in rows), Decimal(0))

    def today(self) -> date:
        return self._clock().date()

    # Approvals: one row per request, bound to the exact action by its key.

    def open_approval(self, action_key: str) -> sqlite3.Row | None:
        """The newest approval for this action that has not been used up yet."""

        return self._db.execute(
            "SELECT * FROM approvals WHERE action_key = ? AND consumed = 0 ORDER BY id DESC LIMIT 1", (action_key,)
        ).fetchone()

    def request_approval(self, action_key: str, tool: str, summary: str, reason: str) -> int:
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO approvals (action_key, tool, summary, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (action_key, tool, summary, reason, self._clock().isoformat()),
            )
        return int(cursor.lastrowid)

    def resolve_approval(self, approval_id: int, approved: bool) -> bool:
        with self._db:
            cursor = self._db.execute(
                "UPDATE approvals SET status = ?, resolved_at = ? WHERE id = ? AND status = 'pending'",
                ("approved" if approved else "declined", self._clock().isoformat(), approval_id),
            )
        return cursor.rowcount == 1

    def consume_approval(self, approval_id: int) -> None:
        with self._db:
            self._db.execute("UPDATE approvals SET consumed = 1 WHERE id = ?", (approval_id,))

    def pending_approvals(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM approvals WHERE status = 'pending' ORDER BY id").fetchall()


class DecisionLog:
    """Append-only trace: one JSON object per proposed action, whatever its outcome."""

    def __init__(self, path: Path, secrets: Callable[[], Iterable[str]], clock: Clock = datetime.now) -> None:
        self._path = path
        self._secrets = secrets
        self._clock = clock

    def write(self, record: dict[str, Any]) -> None:
        line = json.dumps({"at": self._clock().isoformat(timespec="seconds"), **record}, ensure_ascii=False)
        for secret in self._secrets():  # belt and braces: a credential must never reach disk
            line = line.replace(secret, "[REDACTED]")
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def read(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        return [json.loads(line) for line in self._path.read_text(encoding="utf-8").splitlines() if line]
