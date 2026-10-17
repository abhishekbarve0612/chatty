"""Memory controls: the person can see, correct and remove what a character remembers.

Every change applies at once, in one transaction, and bumps the item's revision. Edits
must name the revision they were made against, so an edit based on a stale view is
refused (409) instead of overwriting something newer. Background work checks revisions
the same way (consolidation.py), so a correction or a deletion always wins over a
consolidation that was already running.

Deletion is a hard delete: no tombstone text is kept anywhere. Once a deletion has
returned, the item is never on a board again.
"""

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from chatty.errors import TurnRejected
from chatty.events import Events
from chatty.memory import (
    Memory,
    delete_notes,
    note_view,
    read_relationship,
    reindex_note,
    thread_view,
)
from chatty.personas import PERSONAS
from chatty.store import Store

MAX_BOUNDARIES = 20
GIST_CHARS, DETAIL_CHARS, BOUNDARY_CHARS = 160, 600, 120
THREAD_STATUSES = ("open", "resolved", "dismissed")

# Called with (persona_id, refs) after memory changed; refs None means "anything".
OnChange = Callable[[str, set[str] | None], None]


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _not_found(what: str) -> TurnRejected:
    return TurnRejected("not_found", f"No {what} with that id.", 404)


def _stale(current: int) -> TurnRejected:
    return TurnRejected(
        "stale_revision",
        f"This changed since you loaded it (now at revision {current}). Reload and try again.",
        409,
    )


def _text(value: str, field: str, limit: int, *, allow_empty: bool = False) -> str:
    text = value.strip()
    if not text and not allow_empty:
        raise TurnRejected("bad_memory", f"{field} can't be empty.", 422)
    if len(text) > limit:
        raise TurnRejected("bad_memory", f"{field} can be up to {limit} characters.", 422)
    return text


def check_persona(persona_id: str) -> str:
    if persona_id not in PERSONAS:
        raise TurnRejected("unknown_persona", "No character with that id.", 422)
    return persona_id


class Controls:
    def __init__(
        self,
        store: Store,
        memory: Memory,
        events: Events,
        *,
        clock: Callable[[], datetime],
        tz: ZoneInfo,
        on_change: OnChange,
    ) -> None:
        self._store = store
        self._memory = memory
        self._events = events
        self._clock = clock
        self._tz = tz
        self._on_change = on_change

    def changed(self, persona_id: str, reason: str, refs: set[str] | None = None) -> None:
        self._on_change(persona_id, refs)
        self._events.publish(
            "memory_changed",
            {"persona_id": persona_id, "reason": reason, "refs": sorted(refs or ())},
        )

    # notes

    async def edit_note(
        self,
        note_id: int,
        *,
        revision: int,
        gist: str | None = None,
        detail: str | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any]:
        if gist is not None:
            gist = _text(gist, "gist", GIST_CHARS)
        if detail is not None:
            detail = _text(detail, "detail", DETAIL_CHARS, allow_empty=True)
        rewritten = gist is not None or detail is not None
        now = self._clock()

        def q(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT persona_id, revision FROM notes WHERE id = ?", (note_id,)
            ).fetchone()
            if row is None:
                return None
            if row["revision"] != revision:
                raise _stale(row["revision"])
            # A corrected memory is as they remember it now: no longer blurred.
            conn.execute(
                "UPDATE notes SET gist = COALESCE(?, gist), detail = COALESCE(?, detail), "
                "pinned = COALESCE(?, pinned), "
                "gist_rung = CASE WHEN ? THEN 0 ELSE gist_rung END, "
                "updated_at = ?, revision = revision + 1 WHERE id = ?",
                (
                    gist,
                    detail,
                    None if pinned is None else int(pinned),
                    int(rewritten),
                    _iso(now),
                    note_id,
                ),
            )
            if rewritten:
                reindex_note(conn, note_id)
            return row["persona_id"]

        persona_id = await self._store.run(q)
        if persona_id is None:
            raise _not_found("note")
        self.changed(persona_id, "edited", {f"note:{note_id}"})
        note = await self._memory.note(note_id)
        assert note is not None
        return note_view(note, now)

    async def delete_note(self, note_id: int) -> dict[str, Any]:
        def q(conn: sqlite3.Connection) -> str | None:
            row = conn.execute("SELECT persona_id FROM notes WHERE id = ?", (note_id,)).fetchone()
            if row is None:
                return None
            delete_notes(conn, row["persona_id"], [note_id])
            return row["persona_id"]

        persona_id = await self._store.run(q)
        if persona_id is None:
            raise _not_found("note")
        self.changed(persona_id, "deleted", {f"note:{note_id}"})
        return {"deleted": f"note:{note_id}", "persona_id": persona_id}

    # threads

    async def edit_thread(
        self, thread_id: int, *, revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        """changes may hold status (open | resolved | dismissed), due_on (a date, or None
        to clear it) and outcome."""
        sets: list[str] = []
        args: list[Any] = []
        if "status" in changes:
            if changes["status"] not in THREAD_STATUSES:
                choices = ", ".join(THREAD_STATUSES)
                raise TurnRejected("bad_memory", f"status must be one of: {choices}.", 422)
            sets.append("status = ?")
            args.append(changes["status"])
        if "due_on" in changes:
            due = changes["due_on"]
            if due is not None and not isinstance(due, date):
                raise TurnRejected("bad_memory", "due_on must be YYYY-MM-DD or null.", 422)
            sets.append("due_on = ?")
            args.append(due.isoformat() if due else None)
            # A new date is a new chance to ask about it.
            sets.append("last_asked_at = NULL")
        if "outcome" in changes:
            outcome = changes["outcome"]
            sets.append("outcome = ?")
            args.append(_text(outcome, "outcome", 200) if outcome else None)
        if not sets:
            raise TurnRejected("bad_memory", "Nothing to change.", 422)
        now = self._clock()

        def q(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT persona_id, revision FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
            if row is None:
                return None
            if row["revision"] != revision:
                raise _stale(row["revision"])
            conn.execute(
                f"UPDATE threads SET {', '.join(sets)}, updated_at = ?, "
                "revision = revision + 1 WHERE id = ?",
                (*args, _iso(now), thread_id),
            )
            return row["persona_id"]

        persona_id = await self._store.run(q)
        if persona_id is None:
            raise _not_found("thread")
        self.changed(persona_id, "thread", {f"thread:{thread_id}"})
        thread = await self._memory.thread(thread_id)
        assert thread is not None
        return thread_view(thread, now, now.astimezone(self._tz).date())

    # boundaries

    async def add_boundary(self, persona_id: str, text: str) -> dict[str, Any]:
        check_persona(persona_id)
        text = _text(text, "boundary", BOUNDARY_CHARS)
        now = self._clock()

        def q(conn: sqlite3.Connection) -> tuple[list[str], int]:
            _ensure_relationship(conn, persona_id, now)
            rel = read_relationship(conn, persona_id)
            boundaries = list(rel.boundaries)
            if text.casefold() not in {b.casefold() for b in boundaries}:
                if len(boundaries) >= MAX_BOUNDARIES:
                    raise TurnRejected(
                        "too_many_boundaries",
                        f"Up to {MAX_BOUNDARIES}. Remove one first.",
                        422,
                    )
                boundaries.append(text)
                _set_boundaries(conn, persona_id, boundaries, now)
                return boundaries, rel.revision + 1
            return boundaries, rel.revision

        boundaries, revision = await self._store.run(q)
        self.changed(persona_id, "boundaries")
        return {"persona_id": persona_id, "boundaries": boundaries, "revision": revision}

    async def remove_boundary(
        self, persona_id: str, index: int, revision: int | None = None
    ) -> dict[str, Any]:
        check_persona(persona_id)
        now = self._clock()

        def q(conn: sqlite3.Connection) -> tuple[list[str], int]:
            rel = read_relationship(conn, persona_id)
            if revision is not None and rel.revision != revision:
                raise _stale(rel.revision)
            boundaries = list(rel.boundaries)
            if not 0 <= index < len(boundaries):
                raise _not_found("boundary")
            del boundaries[index]
            _set_boundaries(conn, persona_id, boundaries, now)
            return boundaries, rel.revision + 1

        boundaries, current = await self._store.run(q)
        self.changed(persona_id, "boundaries")
        return {"persona_id": persona_id, "boundaries": boundaries, "revision": current}

    # settings

    async def set_enabled(self, persona_id: str, enabled: bool) -> dict[str, Any]:
        check_persona(persona_id)
        await self._store.set_setting(f"memory_enabled:{persona_id}", "1" if enabled else "0")
        self.changed(persona_id, "settings")
        return {"persona_id": persona_id, "enabled": enabled}

    # reading

    async def export(self, persona_id: str) -> dict[str, Any]:
        """Everything a character remembers, as plain JSON. No transcripts."""
        check_persona(persona_id)
        now = self._clock()
        today = now.astimezone(self._tz).date()
        notes = await self._memory.notes(persona_id, limit=1_000_000)
        threads = await self._memory.threads(
            persona_id, ("open", "asked", "resolved", "dismissed", "archived")
        )
        rel = await self._memory.relationship(persona_id)

        def entities(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT kind, name, aliases, relation FROM entities WHERE persona_id = ? "
                "ORDER BY name",
                (persona_id,),
            ).fetchall()

        return {
            "persona_id": persona_id,
            "exported_at": now.isoformat(),
            "enabled": await self._memory.enabled(persona_id),
            "relationship": {
                "sessions": rel.sessions,
                "exchanges": rel.exchanges,
                "first_met_at": rel.first_met_at.isoformat() if rel.first_met_at else None,
                "support_style": rel.support_style,
                "nicknames": list(rel.nicknames),
                "boundaries": list(rel.boundaries),
                "last_summary": rel.last_summary,
                "closeness_level": rel.level,
            },
            "notes": [note_view(n, now) for n in notes],
            "threads": [thread_view(t, now, today) for t in threads],
            "people": [
                {
                    "kind": r["kind"],
                    "name": r["name"],
                    "aliases": json.loads(r["aliases"]),
                    "relation": r["relation"],
                }
                for r in await self._store.run(entities)
            ],
            "canon": [
                {"kind": c.kind, "content": c.content, "created_at": c.created_at.isoformat()}
                for c in await self._memory.canon(persona_id, limit=1_000_000)
            ],
        }

    async def explain(self, message_id: int) -> dict[str, Any]:
        """Why did this come up? The memories a reply drew on, resolved for display.
        Never prompt text or model reasoning. A memory deleted since then is listed as
        forgotten, without its text."""
        found = await self._store.message(message_id)
        if found is None:
            raise _not_found("message")
        message, persona_id = found
        now = self._clock()
        today = now.astimezone(self._tz).date()
        items: list[dict[str, Any]] = []
        for ref in message.memory_refs:
            kind, _, raw = ref.partition(":")
            item: dict[str, Any] = {"ref": ref, "type": kind, "status": "forgotten"}
            if kind == "note" and (note := await self._memory.note(int(raw))):
                if note.persona_id == persona_id:
                    item.update(status="present", note=note_view(note, now))
            elif kind == "thread" and (thread := await self._memory.thread(int(raw))):
                if thread.persona_id == persona_id:
                    item.update(status="present", thread=thread_view(thread, now, today))
            items.append(item)
        return {"message_id": message_id, "persona_id": persona_id, "items": items}


def _ensure_relationship(conn: sqlite3.Connection, persona_id: str, now: datetime) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO relationship(persona_id, updated_at) VALUES (?, ?)",
        (persona_id, _iso(now)),
    )


def _set_boundaries(
    conn: sqlite3.Connection, persona_id: str, boundaries: list[str], now: datetime
) -> None:
    conn.execute(
        "UPDATE relationship SET boundaries = ?, updated_at = ?, revision = revision + 1 "
        "WHERE persona_id = ?",
        (json.dumps(boundaries), _iso(now), persona_id),
    )


def forget_everything(conn: sqlite3.Connection, persona_id: str) -> dict[str, int]:
    """Everything this character remembers about them, gone in one transaction: notes,
    people, threads, canon and the relationship (boundaries included). Conversations
    still waiting to be remembered are skipped, and the epoch moves on so a consolidation
    already in flight writes nothing. Memory settings stay as they are."""
    note_ids = [
        r[0] for r in conn.execute("SELECT id FROM notes WHERE persona_id = ?", (persona_id,))
    ]
    deleted = delete_notes(conn, persona_id, note_ids)
    counts = {"notes": len(deleted)}
    for table in ("threads", "canon", "entities", "relationship", "character_state"):
        counts[table] = conn.execute(
            f"DELETE FROM {table} WHERE persona_id = ?", (persona_id,)
        ).rowcount
    conn.execute(
        "UPDATE sessions SET consolidation = 'skipped' "
        "WHERE persona_id = ? AND consolidation = 'pending'",
        (persona_id,),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1",
        (f"memory_epoch:{persona_id}",),
    )
    conn.execute("DELETE FROM settings WHERE key = ?", (f"last_seen_at:{persona_id}",))
    return counts
