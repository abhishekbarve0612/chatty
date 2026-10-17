"""Short-term store: settings, conversations, and their temporary transcripts.

Transcripts here are deliberately short-lived (see retention.py). Calls run in a worker
thread so SQLite never blocks the event loop.
"""

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, TypeVar

from chatty.migrations import migrate
from chatty.pricing import Cost
from chatty.retention import Retention, SessionStats
from chatty.rhythm import word_count

Role = Literal["user", "assistant"]
T = TypeVar("T")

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
    consolidation: str | None = None  # pending | done | skipped; None before memory existed
    consolidated_at: datetime | None = None
    fold_text: str | None = None
    fold_upto: int | None = None  # last message id covered by fold_text


@dataclass(frozen=True)
class JobRow:
    id: int
    kind: str
    key: str
    session_id: str | None
    persona_id: str | None
    status: str
    attempts: int
    external_id: str | None
    payload: str | None = None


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
    memory_refs: tuple[str, ...] = ()
    memory_request: bool = False


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        migrate(self._conn)
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    async def run(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run fn(connection) in one transaction, off the event loop."""
        return await self._run(lambda: fn(self._conn))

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

    async def delete_setting(self, key: str) -> None:
        await self._run(lambda: self._conn.execute("DELETE FROM settings WHERE key = ?", (key,)))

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

    async def set_consolidation(self, session_id: str, status: str, now: datetime) -> None:
        def q():
            self._conn.execute(
                "UPDATE sessions SET consolidation = ?, "
                "consolidated_at = CASE WHEN ? IN ('done', 'skipped') THEN ? "
                "ELSE consolidated_at END, "
                "consolidation_requested_at = CASE WHEN ? = 'pending' THEN ? "
                "ELSE consolidation_requested_at END WHERE id = ?",
                (status, status, _ts(now), status, _ts(now), session_id),
            )

        await self._run(q)

    async def set_fold(self, session_id: str, text: str, upto: int) -> None:
        """Keep the newest fold only; an older one finishing late is ignored."""

        def q():
            self._conn.execute(
                "UPDATE sessions SET fold_text = ?, fold_upto = ? "
                "WHERE id = ? AND (fold_upto IS NULL OR fold_upto < ?)",
                (text, upto, session_id, upto),
            )

        await self._run(q)

    async def set_memory_refs(self, message_id: int, refs: list[str]) -> None:
        await self._run(
            lambda: self._conn.execute(
                "UPDATE messages SET memory_refs = ? WHERE id = ?",
                (json.dumps(refs) if refs else None, message_id),
            )
        )

    async def idle_sessions(self, before: datetime) -> list[SessionRow]:
        def q():
            return self._conn.execute(
                "SELECT * FROM sessions WHERE ended_at IS NULL AND last_active_at < ?",
                (_ts(before),),
            ).fetchall()

        return [_session(r) for r in await self._run(q)]

    async def purge_expired(self, now: datetime, *, hold: timedelta = timedelta(days=3)) -> int:
        """Forget transcripts past their window. One still waiting to be remembered is kept
        until its consolidation finishes or fails for good, and at most `hold` after it was
        requested (so a stuck job can't keep text forever). The hold counts from the
        request, not the window: after days offline, the transcript survives until the
        backlog is worked through."""

        def q():
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE retain_until IS NOT NULL AND retain_until <= ? "
                "AND (consolidation IS NOT 'pending' "
                "OR consolidation_requested_at <= ? "
                "OR EXISTS (SELECT 1 FROM jobs WHERE jobs.key = 'consolidation:' || sessions.id "
                "AND jobs.status = 'failed'))",
                (_ts(now), _ts(now - hold)),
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
        memory_request: bool = False,
    ) -> int:
        def q():
            cur = self._conn.execute(
                "INSERT INTO messages(session_id, role, content, delicate, memory_request, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, role, content, int(delicate), int(memory_request), _ts(now)),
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

    # care notices

    async def add_care_notice(
        self, session_id: str, message_id: int | None, level: str, category: str, now: datetime
    ) -> int:
        def q():
            return self._conn.execute(
                "INSERT INTO care_notices(session_id, message_id, level, category, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, message_id, level, category, _ts(now)),
            ).lastrowid

        return await self._run(q)

    async def care_notices(self, session_id: str) -> list[dict]:
        def q():
            return self._conn.execute(
                "SELECT * FROM care_notices WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()

        return [dict(r) for r in await self._run(q)]

    async def dismiss_care_notice(self, notice_id: int, now: datetime) -> dict | None:
        def q():
            self._conn.execute(
                "UPDATE care_notices SET dismissed_at = COALESCE(dismissed_at, ?) WHERE id = ?",
                (_ts(now), notice_id),
            )
            return self._conn.execute(
                "SELECT * FROM care_notices WHERE id = ?", (notice_id,)
            ).fetchone()

        row = await self._run(q)
        return dict(row) if row else None

    # background jobs

    async def enqueue_job(
        self,
        kind: str,
        key: str,
        now: datetime,
        *,
        run_after: datetime,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> bool:
        """Add a job unless one with the same key exists. Returns whether it was added."""

        def q():
            cur = self._conn.execute(
                "INSERT INTO jobs(kind, key, session_id, persona_id, run_after, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(key) DO NOTHING",
                (kind, key, session_id, persona_id, _ts(run_after), _ts(now), _ts(now)),
            )
            return cur.rowcount == 1

        return await self._run(q)

    async def due_jobs(self, kinds: list[str], now: datetime, limit: int = 20) -> list[JobRow]:
        if not kinds:
            return []
        marks = ", ".join("?" for _ in kinds)

        def q():
            return self._conn.execute(
                f"SELECT * FROM jobs WHERE kind IN ({marks}) "
                "AND status IN ('pending', 'submitted') AND run_after <= ? "
                "ORDER BY run_after, id LIMIT ?",
                (*kinds, _ts(now), limit),
            ).fetchall()

        return [_job(r) for r in await self._run(q)]

    async def claim_job(self, job: JobRow, now: datetime) -> bool:
        """Mark a due job as running. A fresh attempt counts; polling a submitted one doesn't."""

        def q():
            cur = self._conn.execute(
                "UPDATE jobs SET status = 'running', updated_at = ?, "
                "attempts = attempts + CASE WHEN status = 'pending' THEN 1 ELSE 0 END "
                "WHERE id = ? AND status = ?",
                (_ts(now), job.id, job.status),
            )
            return cur.rowcount == 1

        return await self._run(q)

    async def set_job(
        self,
        job_id: int,
        status: str,
        now: datetime,
        *,
        run_after: datetime | None = None,
        external_id: str | None = None,
        error_code: str | None = None,
        payload: str | None = None,
    ) -> None:
        def q():
            self._conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ?, "
                "run_after = COALESCE(?, run_after), external_id = COALESCE(?, external_id), "
                "payload = COALESCE(?, payload), error_code = ? WHERE id = ?",
                (
                    status,
                    _ts(now),
                    _ts(run_after) if run_after else None,
                    external_id,
                    payload,
                    error_code,
                    job_id,
                ),
            )

        await self._run(q)

    async def requeue_interrupted_jobs(self, now: datetime) -> int:
        """Jobs left 'running' by a crash or restart become due again. The interrupted run
        still counts as an attempt, so a job that takes the process down can't loop."""

        def q():
            cur = self._conn.execute(
                "UPDATE jobs SET status = CASE WHEN external_id IS NULL THEN 'pending' "
                "ELSE 'submitted' END, updated_at = ? WHERE status = 'running'",
                (_ts(now),),
            )
            return cur.rowcount

        return await self._run(q)

    async def get_job_by_id(self, job_id: int) -> JobRow | None:
        def q():
            return self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

        row = await self._run(q)
        return _job(row) if row else None

    async def get_job(self, key: str) -> JobRow | None:
        def q():
            return self._conn.execute("SELECT * FROM jobs WHERE key = ?", (key,)).fetchone()

        row = await self._run(q)
        return _job(row) if row else None

    async def job_counts(self) -> list[dict]:
        def q():
            return self._conn.execute(
                "SELECT kind, status, COUNT(*) AS n, MAX(updated_at) AS last_at FROM jobs "
                "GROUP BY kind, status ORDER BY kind, status"
            ).fetchall()

        return [dict(r) for r in await self._run(q)]

    async def recent_job_failures(self, limit: int = 10) -> list[dict]:
        def q():
            return self._conn.execute(
                "SELECT id, kind, error_code, attempts, updated_at FROM jobs "
                "WHERE error_code IS NOT NULL ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

        return [dict(r) for r in await self._run(q)]

    async def messages(self, session_id: str) -> list[MessageRow]:
        def q():
            return self._conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()

        return [_message(r) for r in await self._run(q)]

    async def message(self, message_id: int) -> tuple[MessageRow, str] | None:
        """One message and the character it was said to."""

        def q():
            return self._conn.execute(
                "SELECT m.*, s.persona_id FROM messages m JOIN sessions s ON s.id = m.session_id "
                "WHERE m.id = ?",
                (message_id,),
            ).fetchone()

        row = await self._run(q)
        return (_message(row), row["persona_id"]) if row else None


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
        consolidation=row["consolidation"],
        consolidated_at=_dt(row["consolidated_at"]),
        fold_text=row["fold_text"],
        fold_upto=row["fold_upto"],
    )


def _job(row: sqlite3.Row) -> JobRow:
    return JobRow(
        id=row["id"],
        kind=row["kind"],
        key=row["key"],
        session_id=row["session_id"],
        persona_id=row["persona_id"],
        status=row["status"],
        attempts=row["attempts"],
        external_id=row["external_id"],
        payload=row["payload"],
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
        memory_refs=tuple(json.loads(row["memory_refs"])) if row["memory_refs"] else (),
        memory_request=bool(row["memory_request"]),
    )
