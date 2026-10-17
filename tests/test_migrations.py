import sqlite3

import pytest

from chatty.migrations import MIGRATIONS, migrate
from chatty.store import Store


def tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_new_database_gets_every_step(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    conn = store._conn
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert {"settings", "sessions", "messages", "spend", "jobs"} <= tables(conn)
    store.close()


def test_pre_versioning_database_is_upgraded_in_place(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE spend (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, created_at TEXT NOT NULL,
            session_id TEXT, persona_id TEXT, message_id INTEGER, model TEXT,
            status TEXT NOT NULL, usd REAL, uncached_usd REAL,
            input_tokens INTEGER NOT NULL DEFAULT 0, cache_write_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER,
            input_usd REAL, cache_write_usd REAL, cache_read_usd REAL, output_usd REAL
        );
        INSERT INTO settings VALUES ('persona_id', 'frieren');
        INSERT INTO spend(kind, created_at, status, usd)
            VALUES ('reply', '2026-10-01', 'exact', 0.01);
        """
    )
    old.close()

    store = Store(path)
    conn = store._conn
    columns = {r[1] for r in conn.execute("PRAGMA table_info(spend)")}
    assert {"background", "outcome", "error_code", "duration_ms", "effort"} <= columns
    assert conn.execute("SELECT value FROM settings").fetchone()[0] == "frieren"
    assert conn.execute("SELECT outcome FROM spend").fetchone()[0] == "unrecorded"
    store.close()


def test_migrating_twice_is_a_no_op(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite3")
    assert migrate(conn) == len(MIGRATIONS)
    assert migrate(conn) == len(MIGRATIONS)


def test_a_failed_step_leaves_the_previous_version(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite3")

    def broken(c: sqlite3.Connection) -> None:
        c.execute("CREATE TABLE half_done (x)")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        migrate(conn, (*MIGRATIONS, broken))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert "half_done" not in tables(conn)


def test_refuses_a_database_from_a_newer_app(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite3")
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(RuntimeError, match="newer"):
        migrate(conn)
