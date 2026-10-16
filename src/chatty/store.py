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

from chatty.pricing import Cost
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

-- Every model call the app makes, with tokens and estimated cost. Metadata only: no
-- message text, and no foreign keys, so totals outlive the transcripts they came from.
CREATE TABLE IF NOT EXISTS spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    session_id TEXT,
    persona_id TEXT,
    message_id INTEGER,
    model TEXT,
    status TEXT NOT NULL,
    usd REAL,
    uncached_usd REAL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER,
    input_usd REAL,
    cache_write_usd REAL,
    cache_read_usd REAL,
    output_usd REAL
);
CREATE INDEX IF NOT EXISTS spend_by_session ON spend(session_id);
CREATE INDEX IF NOT EXISTS spend_by_message ON spend(message_id);
"""

# Columns added to the call log after it first shipped; added in place on older databases.
_SPEND_COLUMNS = {
    "background": "INTEGER NOT NULL DEFAULT 0",
    "outcome": "TEXT NOT NULL DEFAULT 'unrecorded'",
    "error_code": "TEXT",
    "duration_ms": "INTEGER",
    "effort": "TEXT",
}
_SPEND_INDEXES = """
CREATE INDEX IF NOT EXISTS spend_by_time ON spend(created_at);
CREATE INDEX IF NOT EXISTS spend_by_kind ON spend(kind, created_at);
"""

# Allowed group-by keys for call totals, mapped to their SQL expressions.
GROUPABLE = {
    "kind": "kind",
    "background": "background",
    "outcome": "outcome",
    "model": "model",
    "persona_id": "persona_id",
    "session_id": "session_id",
    "day": None,  # local calendar date; see call_totals(day_offset_minutes=...)
}


@dataclass(frozen=True)
class CallEntry:
    """One LLM request, as the call log stores it. Never holds prompt or reply text."""

    kind: str
    background: bool
    outcome: str  # completed | stopped | error | declined
    cost: Cost
    created_at: datetime
    duration_ms: int | None = None
    effort: str | None = None
    error_code: str | None = None
    session_id: str | None = None
    persona_id: str | None = None
    message_id: int | None = None


@dataclass(frozen=True)
class CallFilter:
    kind: str | None = None
    background: bool | None = None
    outcome: str | None = None
    model: str | None = None
    persona_id: str | None = None
    session_id: str | None = None
    since: datetime | None = None
    until: datetime | None = None

    def sql(self) -> tuple[str, tuple]:
        clauses: list[str] = []
        params: list = []
        for column in ("kind", "outcome", "model", "persona_id", "session_id"):
            value = getattr(self, column)
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if self.background is not None:
            clauses.append("background = ?")
            params.append(int(self.background))
        if self.since is not None:
            clauses.append("created_at >= ?")
            params.append(_ts(self.since))
        if self.until is not None:
            clauses.append("created_at < ?")
            params.append(_ts(self.until))
        return (" AND ".join(clauses) or "1 = 1"), tuple(params)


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
        self._migrate()
        self._lock = threading.Lock()

    def _migrate(self) -> None:
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(spend)")}
        for column, definition in _SPEND_COLUMNS.items():
            if column not in existing:
                self._conn.execute(f"ALTER TABLE spend ADD COLUMN {column} {definition}")
        self._conn.executescript(_SPEND_INDEXES)
        self._conn.commit()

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

    # LLM call log

    async def record_call(self, entry: CallEntry) -> int:
        cost = entry.cost

        def q():
            cur = self._conn.execute(
                "INSERT INTO spend(kind, background, outcome, error_code, created_at, "
                "duration_ms, effort, session_id, persona_id, message_id, model, status, usd, "
                "uncached_usd, input_tokens, cache_write_tokens, cache_read_tokens, "
                "output_tokens, input_usd, cache_write_usd, cache_read_usd, output_usd) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.kind,
                    int(entry.background),
                    entry.outcome,
                    entry.error_code,
                    _ts(entry.created_at),
                    entry.duration_ms,
                    entry.effort,
                    entry.session_id,
                    entry.persona_id,
                    entry.message_id,
                    cost.model,
                    cost.status,
                    cost.usd,
                    cost.uncached_usd,
                    cost.input_tokens,
                    cost.cache_write_tokens,
                    cost.cache_read_tokens,
                    cost.output_tokens,
                    cost.parts_usd.get("input"),
                    cost.parts_usd.get("cache_write"),
                    cost.parts_usd.get("cache_read"),
                    cost.parts_usd.get("output"),
                ),
            )
            return cur.lastrowid

        return await self._run(q)

    async def get_call(self, call_id: int) -> dict | None:
        def q():
            return self._conn.execute("SELECT * FROM spend WHERE id = ?", (call_id,)).fetchone()

        row = await self._run(q)
        return _call_dict(row) if row else None

    async def list_calls(
        self, filters: CallFilter, *, limit: int, before_id: int | None = None
    ) -> list[dict]:
        """Newest first. Page with before_id = the last id of the previous page."""
        where, params = filters.sql()
        if before_id is not None:
            where += " AND id < ?"
            params += (before_id,)

        def q():
            return self._conn.execute(
                f"SELECT * FROM spend WHERE {where} ORDER BY id DESC LIMIT ?", (*params, limit)
            ).fetchall()

        return [_call_dict(r) for r in await self._run(q)]

    async def message_costs(self, session_id: str) -> dict[int, dict]:
        def q():
            return self._conn.execute(
                "SELECT * FROM spend WHERE session_id = ? AND message_id IS NOT NULL",
                (session_id,),
            ).fetchall()

        return {r["message_id"]: _call_dict(r) for r in await self._run(q)}

    async def spend_rows(self, session_id: str) -> list[dict]:
        def q():
            return self._conn.execute(
                "SELECT * FROM spend WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()

        return [_call_dict(r) for r in await self._run(q)]

    async def call_totals(
        self,
        filters: CallFilter | None = None,
        *,
        group_by: str | None = None,
        day_offset_minutes: int = 0,
    ) -> list[dict]:
        """Aggregate the call log, optionally grouped by one of GROUPABLE."""
        where, params = (filters or CallFilter()).sql()
        if group_by is not None and group_by not in GROUPABLE:
            raise ValueError(f"cannot group by {group_by!r}")
        if group_by == "day":
            key = f"substr(datetime(created_at, '{int(day_offset_minutes):+d} minutes'), 1, 10)"
        else:
            key = GROUPABLE[group_by] if group_by else "NULL"
        sql = (
            f"SELECT {key} AS key, COUNT(*) AS calls, COALESCE(SUM(usd), 0) AS usd, "
            "COALESCE(SUM(uncached_usd), 0) AS uncached_usd, "
            "SUM(CASE WHEN status IN ('partial', 'unknown', 'unpriced') THEN 1 ELSE 0 END) "
            "AS incomplete, "
            "SUM(CASE WHEN outcome = 'completed' THEN 1 ELSE 0 END) AS completed, "
            "SUM(CASE WHEN outcome = 'stopped' THEN 1 ELSE 0 END) AS stopped, "
            "SUM(CASE WHEN outcome IN ('error', 'declined') THEN 1 ELSE 0 END) AS failed, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens, "
            "COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "AVG(duration_ms) AS avg_duration_ms, "
            "MIN(created_at) AS first_at, MAX(created_at) AS last_at "
            f"FROM spend WHERE {where}"
        )
        if group_by:
            sql += f" GROUP BY key ORDER BY {'key' if group_by == 'day' else 'usd DESC'}"

        rows = await self._run(lambda: self._conn.execute(sql, params).fetchall())
        return [_totals_dict(r) for r in rows if r["calls"]]

    async def messages(self, session_id: str) -> list[MessageRow]:
        def q():
            return self._conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()

        return [_message(r) for r in await self._run(q)]


def _call_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "background": bool(row["background"]),
        "outcome": row["outcome"],
        "error_code": row["error_code"],
        "duration_ms": row["duration_ms"],
        "effort": row["effort"],
        "session_id": row["session_id"],
        "persona_id": row["persona_id"],
        "created_at": row["created_at"],
        "message_id": row["message_id"],
        "model": row["model"],
        "status": row["status"],
        "usd": row["usd"],
        "uncached_usd": row["uncached_usd"],
        "input_tokens": row["input_tokens"],
        "cache_write_tokens": row["cache_write_tokens"],
        "cache_read_tokens": row["cache_read_tokens"],
        "output_tokens": row["output_tokens"],
        "parts_usd": {
            key: row[f"{key}_usd"]
            for key in ("input", "cache_write", "cache_read", "output")
            if row[f"{key}_usd"] is not None
        },
    }


def _totals_dict(row: sqlite3.Row) -> dict:
    avg = row["avg_duration_ms"]
    return {
        "key": row["key"],
        "calls": row["calls"],
        "usd": round(row["usd"], 8),
        "uncached_usd": round(row["uncached_usd"], 8),
        "saved_usd": round(max(0.0, row["uncached_usd"] - row["usd"]), 8),
        "avg_usd": round(row["usd"] / row["calls"], 8),
        "incomplete": row["incomplete"] or 0,
        "completed": row["completed"] or 0,
        "stopped": row["stopped"] or 0,
        "failed": row["failed"] or 0,
        "input_tokens": row["input_tokens"],
        "cache_write_tokens": row["cache_write_tokens"],
        "cache_read_tokens": row["cache_read_tokens"],
        "output_tokens": row["output_tokens"],
        "avg_duration_ms": round(avg) if avg is not None else None,
        "first_at": row["first_at"],
        "last_at": row["last_at"],
    }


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
