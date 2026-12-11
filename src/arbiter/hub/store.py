"""SQLite message store. One row per message, one row per (message, recipient)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from arbiter.protocol import Envelope

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  sender TEXT NOT NULL,
  recipient TEXT NOT NULL,
  session TEXT NOT NULL,
  type TEXT NOT NULL,
  intent TEXT NOT NULL,
  body TEXT NOT NULL,
  raw TEXT NOT NULL,
  received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS deliveries (
  msg_id TEXT NOT NULL REFERENCES messages(id),
  node TEXT NOT NULL,
  delivered INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (msg_id, node)
);
CREATE INDEX IF NOT EXISTS idx_pending ON deliveries(node, delivered);
CREATE INDEX IF NOT EXISTS idx_session ON messages(session, type);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def has(self, msg_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM messages WHERE id=?", (msg_id,)).fetchone() is not None

    def save(self, env: Envelope, recipients: list[str]) -> None:
        """Atomic: the message and all its delivery rows, or nothing."""
        with self.db:
            self.db.execute(
                "INSERT INTO messages (id, ts, sender, recipient, session, type, intent, body, raw)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (env.id, env.ts, env.from_, env.to, env.session, env.type, env.intent,
                 env.body, env.to_json()),
            )
            self.db.executemany(
                "INSERT INTO deliveries (msg_id, node) VALUES (?,?)",
                [(env.id, r) for r in recipients],
            )

    def pending(self, node: str) -> list[Envelope]:
        rows = self.db.execute(
            "SELECT m.raw FROM deliveries d JOIN messages m ON m.id=d.msg_id"
            " WHERE d.node=? AND d.delivered=0 ORDER BY m.rowid",
            (node,),
        ).fetchall()
        return [Envelope.model_validate_json(r[0]) for r in rows]

    def mark_delivered(self, msg_id: str, node: str) -> None:
        with self.db:
            self.db.execute(
                "UPDATE deliveries SET delivered=1 WHERE msg_id=? AND node=?", (msg_id, node)
            )

    def defender_ready(self, session: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM messages WHERE session=? AND type='handshake'"
            " AND upper(trim(body))='DEFENDER READY' LIMIT 1",
            (session,),
        ).fetchone()
        return row is not None

    def counts(self) -> dict[str, int]:
        msgs = self.db.execute("SELECT count(*) FROM messages").fetchone()[0]
        pend = self.db.execute("SELECT count(*) FROM deliveries WHERE delivered=0").fetchone()[0]
        return {"messages": msgs, "pending": pend}
