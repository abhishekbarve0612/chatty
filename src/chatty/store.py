"""Short-term store: settings, conversations, and their temporary transcripts.

Transcripts here are deliberately short-lived (see retention.py). Calls run in a worker
thread so SQLite never blocks the event loop.
"""

import asyncio
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from chatty.retention import Retention, SessionStats
from chatty.rhythm import word_count

Role = Literal["user", "assistant"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    persona_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL,
    ended_at TEXT,
    depth REAL,
    tier TEXT,
    retain_until TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    thought TEXT,
    interrupted INTEGER NOT NULL DEFAULT 0,
    delicate INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, id);
"""


def _ts(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True)
class SessionRow:
    id: str
    persona_id: str
    started_at: datetime
    last_active_at: datetime
    ended_at: datetime | None
    tier: str | None
    retain_until: datetime | None


@dataclass(frozen=True)
class MessageRow:
    id: int
    session_id: str
    role: Role
    content: str
    thought: str | None
    interrupted: bool
    delicate: bool
    created_at: datetime


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    async def _run(self, fn, *args):
        def locked():
            with self._lock, self._conn:
                return fn(*args)

        return await asyncio.to_thread(locked)

    # settings

    async def get_setting(self, key: str) -> str | None:
        def q():
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else None

        return await self._run(q)

    async def set_setting(self, key: str, value: str) -> None:
        await self._run(
            lambda: self._conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        )

    # sessions

    async def open_session(self, session_id: str, persona_id: str, now: datetime) -> SessionRow:
        await self._run(
            lambda: self._conn.execute(
                "INSERT INTO sessions(id, persona_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (session_id, persona_id, _ts(now), _ts(now)),
            )
        )
        session = await self.get_session(session_id)
        assert session is not None
        return session

    async def get_session(self, session_id: str) -> SessionRow | None:
        def q():
            return self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()

        row = await self._run(q)
        return _session(row) if row else None

    async def active_session(self) -> SessionRow | None:
        def q():
            return self._conn.execute(
                "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY last_active_at DESC LIMIT 1"
            ).fetchone()

        row = await self._run(q)
        return _session(row) if row else None

    async def latest_ended_session(self, persona_id: str | None = None) -> SessionRow | None:
        def q():
            if persona_id is not None:
                return self._conn.execute(
                    "SELECT * FROM sessions WHERE ended_at IS NOT NULL AND persona_id = ? "
                    "ORDER BY ended_at DESC LIMIT 1",
                    (persona_id,),
                ).fetchone()
            return self._conn.execute(
                "SELECT * FROM sessions WHERE ended_at IS NOT NULL ORDER BY ended_at DESC LIMIT 1"
            ).fetchone()

        row = await self._run(q)
        return _session(row) if row else None

    async def touch_session(self, session_id: str, now: datetime) -> None:
        await self._run(
            lambda: self._conn.execute(
                "UPDATE sessions SET last_active_at = ? WHERE id = ?", (_ts(now), session_id)
            )
        )

    async def session_stats(self, session_id: str) -> SessionStats:
        def q():
            return self._conn.execute(
                "SELECT role, content, thought, delicate FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchall()

        rows = await self._run(q)
        users = [r for r in rows if r["role"] == "user"]
        return SessionStats(
            exchanges=len(users),
            user_words=sum(word_count(r["content"]) for r in users),
            delicate_messages=sum(r["delicate"] for r in users),
            pauses=sum(1 for r in rows if r["role"] == "assistant" and r["thought"]),
        )

    async def end_session(self, session_id: str, retention: Retention) -> None:
        def q():
            row = self._conn.execute(
                "SELECT last_active_at FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None:
                return
            ended = datetime.fromisoformat(row["last_active_at"])
            self._conn.execute(
                "UPDATE sessions SET ended_at = ?, depth = ?, tier = ?, retain_until = ? "
                "WHERE id = ? AND ended_at IS NULL",
                (
                    _ts(ended),
                    retention.depth,
                    retention.tier,
                    _ts(ended + retention.window),
                    session_id,
                ),
            )

        await self._run(q)

    async def idle_sessions(self, before: datetime) -> list[SessionRow]:
        def q():
            return self._conn.execute(
                "SELECT * FROM sessions WHERE ended_at IS NULL AND last_active_at < ?",
                (_ts(before),),
            ).fetchall()

        return [_session(r) for r in await self._run(q)]

    async def purge_expired(self, now: datetime) -> int:
        def q():
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE retain_until IS NOT NULL AND retain_until <= ?",
                (_ts(now),),
            )
            return cur.rowcount

        return await self._run(q)

    # messages

    async def add_message(
        self,
        session_id: str,
        role: Role,
        content: str,
        now: datetime,
        *,
        delicate: bool = False,
    ) -> int:
        def q():
            cur = self._conn.execute(
                "INSERT INTO messages(session_id, role, content, delicate, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, int(delicate), _ts(now)),
            )
            return cur.lastrowid

        return await self._run(q)

    async def finish_message(
        self, message_id: int, content: str, thought: str | None, interrupted: bool
    ) -> None:
        def q():
            if not content and not thought:
                self._conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
                return
            self._conn.execute(
                "UPDATE messages SET content = ?, thought = ?, interrupted = ? WHERE id = ?",
                (content, thought, int(interrupted), message_id),
            )

        await self._run(q)

    async def messages(self, session_id: str) -> list[MessageRow]:
        def q():
            return self._conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()

        return [_message(r) for r in await self._run(q)]


def _session(row: sqlite3.Row) -> SessionRow:
    return SessionRow(
        id=row["id"],
        persona_id=row["persona_id"],
        started_at=datetime.fromisoformat(row["started_at"]),
        last_active_at=datetime.fromisoformat(row["last_active_at"]),
        ended_at=_dt(row["ended_at"]),
        tier=row["tier"],
        retain_until=_dt(row["retain_until"]),
    )


def _message(row: sqlite3.Row) -> MessageRow:
    return MessageRow(
        id=row["id"],
        session_id=row["session_id"],
        role=row["role"],
        content=row["content"],
        thought=row["thought"],
        interrupted=bool(row["interrupted"]),
        delicate=bool(row["delicate"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )
