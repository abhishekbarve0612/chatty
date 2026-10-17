"""Versioned schema changes, tracked with SQLite's `PRAGMA user_version`.

Each migration is a list of statements applied in one transaction together with the new
version number, so a crash never leaves a half-applied step. Append new steps at the end
and never edit a released one.

Databases created before migrations existed have user_version 0 and may already hold
some of these tables, so step 1 is written to be safe on them (IF NOT EXISTS, columns
added only when missing).
"""

import sqlite3
from collections.abc import Callable

Step = Callable[[sqlite3.Connection], None]

# The schema as it stood before versioning; also how a new database starts.
_BASE = (
    """CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        persona_id TEXT NOT NULL,
        started_at TEXT NOT NULL,
        last_active_at TEXT NOT NULL,
        ended_at TEXT,
        depth REAL,
        tier TEXT,
        retain_until TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        thought TEXT,
        interrupted INTEGER NOT NULL DEFAULT 0,
        delicate INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, id)",
    # Every model call the app makes, with tokens and estimated cost. Metadata only: no
    # message text, and no foreign keys, so totals outlive the transcripts they came from.
    """CREATE TABLE IF NOT EXISTS spend (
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
    )""",
    "CREATE INDEX IF NOT EXISTS spend_by_session ON spend(session_id)",
    "CREATE INDEX IF NOT EXISTS spend_by_message ON spend(message_id)",
)

# Columns added to the call log after it first shipped.
_SPEND_COLUMNS = {
    "background": "INTEGER NOT NULL DEFAULT 0",
    "outcome": "TEXT NOT NULL DEFAULT 'unrecorded'",
    "error_code": "TEXT",
    "duration_ms": "INTEGER",
    "effort": "TEXT",
}


def _base(conn: sqlite3.Connection) -> None:
    for statement in _BASE:
        conn.execute(statement)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(spend)")}
    for column, definition in _SPEND_COLUMNS.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE spend ADD COLUMN {column} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS spend_by_time ON spend(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS spend_by_kind ON spend(kind, created_at)")


def _jobs(conn: sqlite3.Connection) -> None:
    # Background work (consolidation, summaries) that must survive a restart. No content:
    # a job points at the session it works on, never at copied text.
    conn.execute(
        """CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE,
            session_id TEXT,
            persona_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'running', 'submitted', 'done', 'failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            run_after TEXT NOT NULL,
            external_id TEXT,
            error_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    conn.execute("CREATE INDEX jobs_due ON jobs(kind, status, run_after)")


MIGRATIONS: tuple[Step, ...] = (_base, _jobs)


def migrate(conn: sqlite3.Connection, steps: tuple[Step, ...] = MIGRATIONS) -> int:
    """Apply every step newer than the database's version. Returns the final version."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(steps):
        raise RuntimeError(
            f"database schema version {version} is newer than this app ({len(steps)})"
        )
    for number, step in enumerate(steps[version:], start=version + 1):
        conn.execute("BEGIN")
        try:
            step(conn)
            conn.execute(f"PRAGMA user_version = {number}")
        except BaseException:
            conn.rollback()
            raise
        conn.commit()
    return len(steps)
