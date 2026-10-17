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


def _memory(conn: sqlite3.Connection) -> None:
    # Durable memory: condensed notes, never transcripts. Everything is scoped to one
    # character (persona_id): a character only knows what was said to it.
    for statement in (
        """CREATE TABLE notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('event', 'preference', 'fact', 'feeling', 'shared_ref')),
            origin TEXT NOT NULL CHECK (origin IN ('user_said', 'character_said', 'inferred')),
            gist TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            gist_rung INTEGER NOT NULL DEFAULT 0,
            salience REAL NOT NULL DEFAULT 0.3,
            pinned INTEGER NOT NULL DEFAULT 0,
            recall_count INTEGER NOT NULL DEFAULT 0,
            last_recalled_at TEXT,
            source_session_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1
        )""",
        "CREATE INDEX notes_by_persona ON notes(persona_id, created_at)",
        # Search index over a note's text and the names linked to it; rowid = notes.id.
        """CREATE VIRTUAL TABLE notes_fts USING fts5(
            gist, detail, names, tokenize = 'porter unicode61 remove_diacritics 2'
        )""",
        """CREATE TABLE entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'person'
                CHECK (kind IN ('person', 'pet', 'place', 'project', 'other')),
            name TEXT NOT NULL COLLATE NOCASE,
            aliases TEXT NOT NULL DEFAULT '[]',
            relation TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (persona_id, name)
        )""",
        """CREATE TABLE note_entities (
            note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
            PRIMARY KEY (note_id, entity_id)
        )""",
        # Unfinished stories worth following up. 'Ready' is computed (open and due), not
        # stored. Elapsed time alone never resolves a thread; it only archives it.
        """CREATE TABLE threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id TEXT NOT NULL,
            summary TEXT NOT NULL,
            due_on TEXT,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'asked', 'resolved', 'dismissed', 'archived')),
            outcome TEXT,
            last_asked_at TEXT,
            source_session_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1
        )""",
        "CREATE INDEX threads_by_persona ON threads(persona_id, status, due_on)",
        # What a character has said about itself, kept beside (never inside) its sheet.
        """CREATE TABLE canon (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('self_fact', 'opinion', 'promise', 'running_joke')),
            content TEXT NOT NULL,
            source_session_id TEXT,
            created_at TEXT NOT NULL
        )""",
        "CREATE INDEX canon_by_persona ON canon(persona_id, created_at)",
        """CREATE TABLE relationship (
            persona_id TEXT PRIMARY KEY,
            sessions INTEGER NOT NULL DEFAULT 0,
            exchanges INTEGER NOT NULL DEFAULT 0,
            first_met_at TEXT,
            support_style TEXT NOT NULL DEFAULT 'unknown'
                CHECK (support_style IN ('vent', 'advice', 'mixed', 'unknown')),
            nicknames TEXT NOT NULL DEFAULT '[]',
            boundaries TEXT NOT NULL DEFAULT '[]',
            last_summary TEXT,
            last_summary_at TEXT,
            updated_at TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1
        )""",
        # pending -> done | skipped. NULL for conversations from before memory existed.
        "ALTER TABLE sessions ADD COLUMN consolidation TEXT",
        "ALTER TABLE sessions ADD COLUMN consolidated_at TEXT",
        # When it was handed to consolidation: a pending transcript is held from here.
        "ALTER TABLE sessions ADD COLUMN consolidation_requested_at TEXT",
        # A long conversation's oldest part, folded into a short gist ("earlier today").
        "ALTER TABLE sessions ADD COLUMN fold_text TEXT",
        "ALTER TABLE sessions ADD COLUMN fold_upto INTEGER",
        # Which memories a reply drew on, as ids ("note:12", "thread:3"). No text.
        "ALTER TABLE messages ADD COLUMN memory_refs TEXT",
    ):
        conn.execute(statement)


def _care(conn: sqlite3.Connection) -> None:
    # Care notices shown in a conversation: level and category only, never message text.
    # They go when the conversation's transcript goes.
    conn.execute(
        """CREATE TABLE care_notices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            message_id INTEGER,
            level TEXT NOT NULL CHECK (level IN ('note', 'support', 'urgent')),
            category TEXT NOT NULL,
            created_at TEXT NOT NULL,
            dismissed_at TEXT
        )"""
    )
    conn.execute("CREATE INDEX care_by_session ON care_notices(session_id, created_at)")


def _dynamics(conn: sqlite3.Connection) -> None:
    for statement in (
        # How firmly a note is held; recalling it strengthens it (see memory.activation).
        "ALTER TABLE notes ADD COLUMN strength REAL NOT NULL DEFAULT 1.0",
        # How close the friendship has become, 0..1, and the self-disclosure behind it.
        "ALTER TABLE relationship ADD COLUMN closeness REAL NOT NULL DEFAULT 0",
        "ALTER TABLE relationship ADD COLUMN disclosures INTEGER NOT NULL DEFAULT 0",
        # A light, drifting mood per character. Numbers only.
        """CREATE TABLE character_state (
            persona_id TEXT PRIMARY KEY,
            valence REAL NOT NULL,
            energy REAL NOT NULL,
            updated_at TEXT NOT NULL
        )""",
    ):
        conn.execute(statement)


def _vectors(conn: sqlite3.Connection) -> None:
    # One embedding per note for associative recall, tied to the model that made it and
    # the note revision it describes, so edits and model changes trigger re-embedding.
    conn.execute(
        """CREATE TABLE note_vectors (
            note_id INTEGER PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
            model TEXT NOT NULL,
            revision INTEGER NOT NULL,
            vec BLOB NOT NULL
        )"""
    )


def _controls(conn: sqlite3.Connection) -> None:
    # A message asking the character to forget something or not bring it up. It applies
    # when the conversation is consolidated; until then the UI can show it as pending.
    conn.execute("ALTER TABLE messages ADD COLUMN memory_request INTEGER NOT NULL DEFAULT 0")


def _job_payload(conn: sqlite3.Connection) -> None:
    # What a job handed to an external system needs when it checks back (ids and
    # revisions, never conversation text).
    conn.execute("ALTER TABLE jobs ADD COLUMN payload TEXT")


MIGRATIONS: tuple[Step, ...] = (
    _base,
    _jobs,
    _memory,
    _care,
    _dynamics,
    _vectors,
    _controls,
    _job_payload,
)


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
