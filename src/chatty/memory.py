"""Durable memory for one character's friendship: notes, people, threads, canon.

Memory holds condensed meaning written by consolidation (consolidation.py), never
transcripts. Everything is scoped to a persona: a character only knows what was said to
it. Reads are cheap SQLite queries, so recall can run before every reply.

Vividness comes from activation, a forgetting curve with the spacing effect: a memory
fades with time, more slowly the more it mattered and the more often it has come up, and
recalling it refreshes it. Nothing is deleted by fading; a faint memory only stops
surfacing on its own. Callers see the vivid/hazy/faint label, never the number.
"""

import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from chatty.store import Store

if TYPE_CHECKING:
    from chatty.mood import Mood

Vividness = Literal["vivid", "hazy", "faint"]

VIVIDNESS_LABELS: dict[str, str] = {
    "vivid": "Remembers clearly",
    "hazy": "Remembers roughly",
    "faint": "Has mostly forgotten",
}

# How long an open thread lingers without news before it's archived (never resolved).
THREAD_ARCHIVE_AFTER = timedelta(days=30)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


# Forgetting curve: activation = strength * exp(-elapsed / tau), with
# tau = TAU_DAYS * (1 + recalls) * (1 + 2 * salience). With these defaults an ordinary
# note (salience 0.3, never recalled) stays vivid for about 6 days and hazy for about 15;
# one that mattered (0.8) lasts about twice as long, and each recall stretches it again.
TAU_DAYS = 7.0
VIVID_AT = 0.6
HAZY_AT = 0.25
# Recalling a memory adds this much strength (up to the cap) and restarts its clock.
RECALL_BOOST = 0.15
MAX_STRENGTH = 1.5


def activation(
    *,
    created_at: datetime,
    last_recalled_at: datetime | None,
    recall_count: int,
    salience: float,
    strength: float,
    pinned: bool,
    now: datetime,
) -> float:
    if pinned:
        return 1.0
    since = last_recalled_at if last_recalled_at and last_recalled_at > created_at else created_at
    elapsed_days = max((now - since).total_seconds() / 86400, 0.0)
    tau = TAU_DAYS * (1 + recall_count) * (1 + 2 * min(max(salience, 0.0), 1.0))
    return strength * math.exp(-elapsed_days / tau)


def vividness_of(level: float) -> Vividness:
    if level >= VIVID_AT:
        return "vivid"
    if level >= HAZY_AT:
        return "hazy"
    return "faint"


@dataclass(frozen=True)
class Note:
    id: int
    persona_id: str
    kind: str
    origin: str
    gist: str
    detail: str
    salience: float
    pinned: bool
    recall_count: int
    last_recalled_at: datetime | None
    created_at: datetime
    revision: int
    names: tuple[str, ...] = ()
    strength: float = 1.0
    gist_rung: int = 0

    def activation(self, now: datetime) -> float:
        return activation(
            created_at=self.created_at,
            last_recalled_at=self.last_recalled_at,
            recall_count=self.recall_count,
            salience=self.salience,
            strength=self.strength,
            pinned=self.pinned,
            now=now,
        )

    def vividness(self, now: datetime) -> Vividness:
        return vividness_of(self.activation(now))


@dataclass(frozen=True)
class Thread:
    id: int
    persona_id: str
    summary: str
    due_on: date | None
    status: str
    outcome: str | None
    last_asked_at: datetime | None
    created_at: datetime
    revision: int

    def ready(self, today: date, now: datetime) -> bool:
        """Due, still open, and not asked about in the last day."""
        if self.status != "open" or self.due_on is None or self.due_on > today:
            return False
        return self.last_asked_at is None or now - self.last_asked_at >= timedelta(hours=24)


@dataclass(frozen=True)
class Entity:
    id: int
    kind: str
    name: str
    aliases: tuple[str, ...]
    relation: str | None


@dataclass(frozen=True)
class CanonItem:
    id: int
    kind: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class Relationship:
    persona_id: str
    sessions: int = 0
    exchanges: int = 0
    first_met_at: datetime | None = None
    support_style: str = "unknown"
    nicknames: tuple[str, ...] = ()
    boundaries: tuple[str, ...] = ()
    last_summary: str | None = None
    last_summary_at: datetime | None = None
    revision: int = 0
    closeness: float = 0.0
    disclosures: int = 0

    @property
    def level(self) -> "Closeness":
        return closeness_level(self.closeness)


Closeness = Literal["new", "friendly", "close"]


def closeness(*, sessions: int, exchanges: int, disclosures: int, days_known: float) -> float:
    """0..1: how close the friendship has become. Grows with time spent together, with
    what they've shared (delicate moments), and with how long you've known each other.
    Talking a lot on one day isn't the same as knowing someone for months."""
    return round(
        0.35 * min(1.0, sessions / 20)
        + 0.20 * min(1.0, exchanges / 300)
        + 0.25 * min(1.0, disclosures / 10)
        + 0.20 * min(1.0, days_known / 60),
        3,
    )


def closeness_level(value: float) -> Closeness:
    if value >= 0.5:
        return "close"
    if value >= 0.2:
        return "friendly"
    return "new"


class Memory:
    def __init__(self, store: Store) -> None:
        self._store = store

    # reading

    async def enabled(self, persona_id: str) -> bool:
        return await self._store.run(lambda c: memory_enabled(c, persona_id))

    async def relationship(self, persona_id: str) -> Relationship:
        return await self._store.run(lambda c: read_relationship(c, persona_id))

    async def canon(self, persona_id: str, limit: int = 6) -> list[CanonItem]:
        def q(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT * FROM canon WHERE persona_id = ? ORDER BY created_at DESC, id DESC "
                "LIMIT ?",
                (persona_id, limit),
            ).fetchall()

        return [_canon(r) for r in await self._store.run(q)]

    async def entities(self, persona_id: str) -> list[Entity]:
        def q(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT * FROM entities WHERE persona_id = ? ORDER BY name", (persona_id,)
            ).fetchall()

        return [_entity(r) for r in await self._store.run(q)]

    async def search(
        self, persona_id: str, fts_query: str, limit: int = 20
    ) -> list[tuple[Note, float]]:
        """Notes matching a full-text query, best first, with relevance > 0."""
        if not fts_query:
            return []

        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT n.*, -bm25(notes_fts, 2.0, 1.0, 3.0) AS relevance, {_NAMES} "
                "FROM notes_fts JOIN notes n ON n.id = notes_fts.rowid "
                "WHERE notes_fts MATCH ? AND n.persona_id = ? ORDER BY relevance DESC LIMIT ?",
                (fts_query, persona_id, limit),
            ).fetchall()

        return [(_note(r), max(r["relevance"], 0.0)) for r in await self._store.run(q)]

    async def notes_about(
        self, persona_id: str, entity_ids: list[int], limit: int = 10
    ) -> list[Note]:
        if not entity_ids:
            return []
        marks = ", ".join("?" for _ in entity_ids)

        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT DISTINCT n.*, {_NAMES} FROM notes n "
                f"JOIN note_entities ne ON ne.note_id = n.id WHERE ne.entity_id IN ({marks}) "
                "AND n.persona_id = ? ORDER BY n.salience DESC, n.created_at DESC LIMIT ?",
                (*entity_ids, persona_id, limit),
            ).fetchall()

        return [_note(r) for r in await self._store.run(q)]

    async def fading(
        self, persona_id: str, now: datetime, *, below: float = 0.3, limit: int = 5
    ) -> list[Note]:
        """Notes that have faded and can still blur a step (the gist ladder)."""

        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT n.*, {_NAMES} FROM notes n WHERE persona_id = ? AND pinned = 0 "
                "AND gist_rung < 3 ORDER BY COALESCE(last_recalled_at, created_at) LIMIT 60",
                (persona_id,),
            ).fetchall()

        notes = [_note(r) for r in await self._store.run(q)]
        faded = sorted(
            (n for n in notes if n.activation(now) < below), key=lambda n: n.activation(now)
        )
        return faded[:limit]

    async def entity_ids_for(self, note_ids: list[int]) -> list[int]:
        if not note_ids:
            return []
        marks = ", ".join("?" for _ in note_ids)

        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT DISTINCT entity_id FROM note_entities WHERE note_id IN ({marks})",
                tuple(note_ids),
            ).fetchall()

        return [r[0] for r in await self._store.run(q)]

    async def note(self, note_id: int) -> Note | None:
        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT n.*, {_NAMES} FROM notes n WHERE id = ?", (note_id,)
            ).fetchone()

        row = await self._store.run(q)
        return _note(row) if row else None

    async def thread(self, thread_id: int) -> Thread | None:
        row = await self._store.run(
            lambda c: c.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
        )
        return _thread(row) if row else None

    async def pinned(self, persona_id: str) -> list[Note]:
        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT n.*, {_NAMES} FROM notes n WHERE persona_id = ? AND pinned = 1 "
                "ORDER BY created_at DESC LIMIT 5",
                (persona_id,),
            ).fetchall()

        return [_note(r) for r in await self._store.run(q)]

    async def notes(
        self, persona_id: str, *, limit: int = 50, before_id: int | None = None
    ) -> list[Note]:
        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT n.*, {_NAMES} FROM notes n WHERE persona_id = ? AND id < ? "
                "ORDER BY id DESC LIMIT ?",
                (persona_id, before_id if before_id is not None else 2**62, limit),
            ).fetchall()

        return [_note(r) for r in await self._store.run(q)]

    async def threads(
        self, persona_id: str, statuses: tuple[str, ...] = ("open", "asked")
    ) -> list[Thread]:
        marks = ", ".join("?" for _ in statuses)

        def q(conn: sqlite3.Connection):
            return conn.execute(
                f"SELECT * FROM threads WHERE persona_id = ? AND status IN ({marks}) "
                "ORDER BY due_on IS NULL, due_on, created_at",
                (persona_id, *statuses),
            ).fetchall()

        return [_thread(r) for r in await self._store.run(q)]

    async def counts(self, persona_id: str) -> dict:
        def q(conn: sqlite3.Connection):
            notes = conn.execute(
                "SELECT COUNT(*) FROM notes WHERE persona_id = ?", (persona_id,)
            ).fetchone()[0]
            threads = conn.execute(
                "SELECT COUNT(*) FROM threads WHERE persona_id = ? AND status IN ('open', 'asked')",
                (persona_id,),
            ).fetchone()[0]
            last = conn.execute(
                "SELECT MAX(consolidated_at) FROM sessions WHERE persona_id = ?", (persona_id,)
            ).fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE persona_id = ? AND consolidation = 'pending'",
                (persona_id,),
            ).fetchone()[0]
            # "Forget that" / "don't bring that up" said in chat, not yet applied.
            requests = conn.execute(
                "SELECT COUNT(*) FROM messages m JOIN sessions s ON s.id = m.session_id "
                "WHERE s.persona_id = ? AND m.memory_request = 1 "
                "AND (s.ended_at IS NULL OR s.consolidation = 'pending')",
                (persona_id,),
            ).fetchone()[0]
            return {
                "enabled": memory_enabled(conn, persona_id),
                "notes": notes,
                "threads_open": threads,
                "last_consolidated_at": last,
                "pending": bool(pending),
                "requests_pending": requests,
            }

        return await self._store.run(q)

    # writing

    async def mark_recalled(self, refs: list[str], now: datetime) -> None:
        """A reply used these memories: refresh notes, and note that a thread was asked."""
        note_ids = [int(r.split(":")[1]) for r in refs if r.startswith("note:")]
        thread_ids = [int(r.split(":")[1]) for r in refs if r.startswith("thread:")]

        def q(conn: sqlite3.Connection):
            for nid in note_ids:
                conn.execute(
                    "UPDATE notes SET recall_count = recall_count + 1, last_recalled_at = ?, "
                    "strength = MIN(?, strength + ?) WHERE id = ?",
                    (_iso(now), MAX_STRENGTH, RECALL_BOOST, nid),
                )
            for tid in thread_ids:
                conn.execute(
                    "UPDATE threads SET last_asked_at = ?, updated_at = ?, "
                    "status = CASE WHEN status = 'open' THEN 'asked' ELSE status END, "
                    "revision = revision + 1 WHERE id = ?",
                    (_iso(now), _iso(now), tid),
                )

        await self._store.run(q)

    async def mood(self, persona_id: str) -> "Mood | None":
        from chatty.mood import Mood

        def q(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT * FROM character_state WHERE persona_id = ?", (persona_id,)
            ).fetchone()

        row = await self._store.run(q)
        if row is None:
            return None
        return Mood(row["valence"], row["energy"], datetime.fromisoformat(row["updated_at"]))

    async def set_mood(self, persona_id: str, mood: "Mood") -> None:
        await self._store.run(
            lambda conn: conn.execute(
                "INSERT INTO character_state(persona_id, valence, energy, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(persona_id) DO UPDATE SET "
                "valence = excluded.valence, energy = excluded.energy, "
                "updated_at = excluded.updated_at",
                (persona_id, mood.valence, mood.energy, _iso(mood.at)),
            )
        )

    async def archive_stale_threads(self, now: datetime, today: date) -> int:
        """Open threads with no news for a month are archived. Never marked resolved."""
        cutoff = now - THREAD_ARCHIVE_AFTER
        due_cutoff = (today - THREAD_ARCHIVE_AFTER).isoformat()

        def q(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE threads SET status = 'archived', updated_at = ?, revision = revision + 1 "
                "WHERE status IN ('open', 'asked') AND ("
                "(due_on IS NOT NULL AND due_on < ?) OR (due_on IS NULL AND updated_at < ?))",
                (_iso(now), due_cutoff, _iso(cutoff)),
            )
            return cur.rowcount

        return await self._store.run(q)


def memory_enabled(conn: sqlite3.Connection, persona_id: str) -> bool:
    """Memory is on unless turned off for this character."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (f"memory_enabled:{persona_id}",)
    ).fetchone()
    return row is None or row[0] != "0"


def memory_epoch(conn: sqlite3.Connection, persona_id: str) -> int:
    """Bumped when everything about a character is forgotten, so work that started
    before (a consolidation call in flight) can tell and write nothing."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (f"memory_epoch:{persona_id}",)
    ).fetchone()
    return int(row[0]) if row else 0


def delete_notes(conn: sqlite3.Connection, persona_id: str, note_ids: list[int]) -> list[int]:
    """Hard delete: the note, its search entry, its vector and its links, plus any person
    or place no remaining note mentions. Nothing is left behind. Returns deleted ids."""
    if not note_ids:
        return []
    marks = ", ".join("?" for _ in note_ids)
    found = [
        r[0]
        for r in conn.execute(
            f"SELECT id FROM notes WHERE persona_id = ? AND id IN ({marks})",
            (persona_id, *note_ids),
        )
    ]
    for note_id in found:
        conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (note_id,))
        conn.execute("DELETE FROM note_vectors WHERE note_id = ?", (note_id,))
        conn.execute("DELETE FROM note_entities WHERE note_id = ?", (note_id,))
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    if found:
        conn.execute(
            "DELETE FROM entities WHERE persona_id = ? AND id NOT IN "
            "(SELECT entity_id FROM note_entities)",
            (persona_id,),
        )
    return found


# Linked entity names, as one tab-separated column.
_NAMES = (
    "(SELECT group_concat(e.name, char(9)) FROM note_entities ne JOIN entities e "
    "ON e.id = ne.entity_id WHERE ne.note_id = n.id) AS names"
)


def read_relationship(conn: sqlite3.Connection, persona_id: str) -> Relationship:
    row = conn.execute("SELECT * FROM relationship WHERE persona_id = ?", (persona_id,)).fetchone()
    if row is None:
        return Relationship(persona_id)
    return Relationship(
        persona_id=persona_id,
        sessions=row["sessions"],
        exchanges=row["exchanges"],
        first_met_at=_dt(row["first_met_at"]),
        support_style=row["support_style"],
        nicknames=tuple(json.loads(row["nicknames"])),
        boundaries=tuple(json.loads(row["boundaries"])),
        last_summary=row["last_summary"],
        last_summary_at=_dt(row["last_summary_at"]),
        revision=row["revision"],
        closeness=row["closeness"],
        disclosures=row["disclosures"],
    )


def reindex_note(conn: sqlite3.Connection, note_id: int) -> None:
    """Refresh one note's search entry, including the names linked to it."""
    conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (note_id,))
    row = conn.execute(
        f"SELECT n.gist, n.detail, {_NAMES} FROM notes n WHERE n.id = ?", (note_id,)
    ).fetchone()
    if row is not None:
        conn.execute(
            "INSERT INTO notes_fts(rowid, gist, detail, names) VALUES (?, ?, ?, ?)",
            (note_id, row["gist"], row["detail"], (row["names"] or "").replace("\t", " ")),
        )


def _note(row: sqlite3.Row) -> Note:
    names = row["names"] if "names" in row.keys() else None
    return Note(
        id=row["id"],
        persona_id=row["persona_id"],
        kind=row["kind"],
        origin=row["origin"],
        gist=row["gist"],
        detail=row["detail"],
        salience=row["salience"],
        pinned=bool(row["pinned"]),
        recall_count=row["recall_count"],
        last_recalled_at=_dt(row["last_recalled_at"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        revision=row["revision"],
        names=tuple(names.split("\t")) if names else (),
        strength=row["strength"],
        gist_rung=row["gist_rung"],
    )


def _thread(row: sqlite3.Row) -> Thread:
    return Thread(
        id=row["id"],
        persona_id=row["persona_id"],
        summary=row["summary"],
        due_on=date.fromisoformat(row["due_on"]) if row["due_on"] else None,
        status=row["status"],
        outcome=row["outcome"],
        last_asked_at=_dt(row["last_asked_at"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        revision=row["revision"],
    )


def _entity(row: sqlite3.Row) -> Entity:
    return Entity(
        id=row["id"],
        kind=row["kind"],
        name=row["name"],
        aliases=tuple(json.loads(row["aliases"])),
        relation=row["relation"],
    )


def _canon(row: sqlite3.Row) -> CanonItem:
    return CanonItem(
        id=row["id"],
        kind=row["kind"],
        content=row["content"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


async def memory_report(
    memory: Memory, persona_id: str, limit: int = 50, before_id: int | None = None
) -> dict:
    """The memory view for the API: condensed notes only, with readable vividness."""
    now = datetime.now(UTC)
    today = now.date()
    notes = await memory.notes(persona_id, limit=limit + 1, before_id=before_id)
    page, more = notes[:limit], len(notes) > limit
    rel = await memory.relationship(persona_id)
    threads = await memory.threads(persona_id, ("open", "asked", "resolved"))
    return {
        "persona_id": persona_id,
        **await memory.counts(persona_id),
        "relationship": {
            "sessions": rel.sessions,
            "exchanges": rel.exchanges,
            "first_met_at": rel.first_met_at.isoformat() if rel.first_met_at else None,
            "support_style": rel.support_style,
            "nicknames": list(rel.nicknames),
            "boundaries": list(rel.boundaries),
            "last_summary": rel.last_summary,
            "last_summary_at": rel.last_summary_at.isoformat() if rel.last_summary_at else None,
            "closeness": rel.closeness,
            "closeness_level": rel.level,  # new | friendly | close
            "revision": rel.revision,
        },
        "notes": [note_view(n, now) for n in page],
        "next_before_id": page[-1].id if more and page else None,
        "threads": [thread_view(t, now, today) for t in threads],
        "people": [
            {"id": e.id, "kind": e.kind, "name": e.name, "relation": e.relation}
            for e in await memory.entities(persona_id)
        ],
        "canon": [
            {
                "id": c.id,
                "kind": c.kind,
                "content": c.content,
                "created_at": c.created_at.isoformat(),
            }
            for c in await memory.canon(persona_id, limit=50)
        ],
    }


def thread_view(thread: Thread, now: datetime, today: date) -> dict:
    return {
        "id": thread.id,
        "summary": thread.summary,
        "due_on": thread.due_on.isoformat() if thread.due_on else None,
        "status": thread.status,
        "ready": thread.ready(today, now),
        "outcome": thread.outcome,
        "last_asked_at": thread.last_asked_at.isoformat() if thread.last_asked_at else None,
        "revision": thread.revision,
    }


def note_view(note: Note, now: datetime) -> dict:
    vivid = note.vividness(now)
    return {
        "id": note.id,
        "kind": note.kind,
        "origin": note.origin,
        "gist": note.gist,
        "detail": note.detail,
        "vividness": vivid,
        "vividness_label": VIVIDNESS_LABELS[vivid],
        "pinned": note.pinned,
        "blur": note.gist_rung,  # 0 as remembered; 1-3 as details have faded
        "people": list(note.names),
        "recall_count": note.recall_count,
        "last_recalled_at": note.last_recalled_at.isoformat() if note.last_recalled_at else None,
        "created_at": note.created_at.isoformat(),
        "revision": note.revision,
    }
