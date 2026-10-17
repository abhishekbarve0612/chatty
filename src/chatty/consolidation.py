"""Consolidation: when a conversation ends, decide what the character will remember.

One structured model call per conversation (never mid-chat). Its input is the transcript
plus the little that's already remembered and relevant; its output is a handful of
notes, thread changes, canon and relationship updates, applied in one transaction.
Invalid output changes nothing. Very short chats skip the model call entirely.

Revision checks make the apply safe against edits that land while the call is running:
an update to a note or thread that changed since it was read is dropped, not merged.
If everything was forgotten meanwhile (the memory epoch moved), nothing is written.

With memory_batch on and a provider that has a batch API, the call is submitted as a
batch and the job checks back every few minutes (jobs.PollLater). The revisions it was
shown are kept with the job, so the same checks apply when the result lands. Anything
that goes wrong with the batch falls back to a direct call. With
memory turned off, only requests they made in chat ("forget that", "don't bring up my
dad") are applied.
"""

import json
import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, Field, ValidationError, model_validator

from chatty.embeddings import Vectors
from chatty.events import Events
from chatty.jobs import PollLater
from chatty.memory import (
    Memory,
    Note,
    Thread,
    closeness,
    delete_notes,
    memory_enabled,
    memory_epoch,
    read_relationship,
    reindex_note,
)
from chatty.personas import PERSONAS, Persona
from chatty.providers.base import Provider, ProviderError, WorkerRequest
from chatty.recall import fts_query, terms
from chatty.retention import SessionStats
from chatty.spending import Spending
from chatty.store import JobRow, MessageRow, SessionRow, Store
from chatty.structured import call_structured, json_schema

log = logging.getLogger(__name__)

# Fewer content words than this (after dropping stopwords) is small talk ("hi", "ok gn"):
# count it, don't call a model.
SKIP_BELOW_TERMS = 2
TRANSCRIPT_CHARS = 24_000
MAX_NOTES, MAX_THREADS, MAX_CANON, MAX_FADE = 5, 3, 3, 5
BATCH_POLL = timedelta(minutes=3)


def _first(n: int):
    return AfterValidator(lambda items: items[:n])


def _clip(n: int):
    return AfterValidator(lambda text: text.strip()[:n] if isinstance(text, str) else text)


class EntityOut(BaseModel):
    name: Annotated[str, _clip(60)]
    kind: Literal["person", "pet", "place", "project", "other"] = "person"
    relation: Annotated[str | None, _clip(40)] = None


class NoteOp(BaseModel):
    op: Literal["add", "update"] = "add"
    id: int | None = Field(default=None, description="Existing note id, for update only")
    kind: Literal["event", "preference", "fact", "feeling", "shared_ref"] = "fact"
    origin: Literal["user_said", "character_said", "inferred"] = "user_said"
    gist: Annotated[str, _clip(160)] = Field(description="At most 15 words, as a friend recalls it")
    detail: Annotated[str, _clip(600)] = Field(default="", description="At most 60 words")
    salience: float = Field(default=0.3, description="0 to 1: how much it mattered to them")
    entities: Annotated[list[EntityOut], _first(5)] = []


class ThreadOp(BaseModel):
    op: Literal["add", "update", "resolve", "dismiss"] = "add"
    id: int | None = Field(default=None, description="Existing thread id, except for add")
    summary: Annotated[str, _clip(200)] = ""
    due_on: str | None = Field(default=None, description="YYYY-MM-DD, only when clearly stated")
    outcome: Annotated[str | None, _clip(200)] = None


class CanonOut(BaseModel):
    # Promises are threads (they get followed up and resolved), not canon.
    kind: Literal["self_fact", "opinion", "running_joke"]
    content: Annotated[str, _clip(200)]


class RelationshipOut(BaseModel):
    support_style: Literal["vent", "advice", "mixed", "unknown"] | None = None
    nicknames_add: Annotated[list[Annotated[str, _clip(40)]], _first(3)] = []
    boundaries_add: Annotated[list[Annotated[str, _clip(120)]], _first(3)] = []


class FadeOut(BaseModel):
    id: int
    gist: Annotated[str, _clip(160)] = Field(description="The same memory, one step vaguer")


class ForgetOut(BaseModel):
    notes: Annotated[list[int], _first(10)] = Field(
        default=[], description="Ids of remembered notes they asked you to forget"
    )
    threads: Annotated[list[int], _first(10)] = Field(
        default=[], description="Ids of open threads they asked you to forget"
    )


class Consolidated(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _drop_unknown_canon(cls, data: Any) -> Any:
        """A model without enforced schemas may still file a 'promise' as canon. Drop
        such items rather than failing the whole result."""
        if isinstance(data, dict) and isinstance(data.get("canon"), list):
            allowed = {"self_fact", "opinion", "running_joke"}
            data = {
                **data,
                "canon": [
                    c for c in data["canon"] if isinstance(c, dict) and c.get("kind") in allowed
                ],
            }
        return data

    notes: Annotated[list[NoteOp], _first(MAX_NOTES)] = []
    threads: Annotated[list[ThreadOp], _first(MAX_THREADS)] = []
    canon: Annotated[list[CanonOut], _first(MAX_CANON)] = []
    relationship: RelationshipOut = RelationshipOut()
    summary: Annotated[str, _clip(400)] = Field(
        default="", description="Two sentences: how it went and how it ended"
    )
    fade: Annotated[list[FadeOut], _first(MAX_FADE)] = []
    forget: ForgetOut = ForgetOut()


def system_prompt(persona: Persona) -> str:
    name = persona.name
    return f"""You are the memory of {name}, a fictional character who texts with one \
person ("them"). A conversation just ended. Decide what {name} would genuinely remember, \
the way a friend does: the meaning and the feeling, not quotes.

Remember little. Most chats leave zero to three notes. Skip greetings, small talk, and \
anything already remembered unless it changed. Never invent anything the conversation \
doesn't support. An empty result is fine.

Dates: this memory will be read days or months from now, so never write relative times \
("last week", "tomorrow", "today", "recently", "this weekend"). Work them out from the \
conversation's date and write them plainly: "started guitar around 12 October 2026", \
"interview on Thursday 22 October 2026". If a time is too vague to pin down, leave it out.

notes: things about them, or moments you shared.
- kind: event (happened or will happen), preference, fact, feeling, shared_ref (an inside \
joke or a shared moment).
- origin: user_said when they said it; inferred when you're reading between the lines \
(rarely); character_said only for a shared moment {name} created.
- gist: at most 15 words, the way a friend would recall it. detail: at most 60 words of \
specifics worth keeping (names, dates, why it mattered).
- salience: 0 to 1, how much it mattered to them emotionally.
- To change something already remembered (new information, a correction), use op \
"update" with its id instead of adding a duplicate.
- entities: people, pets, places or projects named in the note, with their relation to \
them ("sister", "manager").

threads: unfinished things a friend would follow up on (an interview, a trip, a hard talk \
coming up), including anything {name} promised to do or ask about later. Give due_on only \
when the date is clear, as YYYY-MM-DD worked out from the conversation's date. When the \
conversation says how an open thread turned out, resolve it with the outcome; dismiss it \
if it no longer matters.

canon: what {name} said about themself in this chat that must stay consistent later \
(self_fact, opinion, running_joke). Only about {name}: never mention them or anything \
about them (that belongs in notes), even for comparison. Promises go in threads, not \
here. Not facts from the original story unless {name} newly stated them here.

relationship: support_style only if it's clear (vent: they want to be heard; advice: \
they want solutions; mixed). nicknames_add: names you used for each other. \
boundaries_add: anything they asked you not to bring up, in their words.

forget: when they asked you to forget something ("forget that", "forget I said it", \
"bhool ja"), list the ids of the remembered notes and threads it covers. If it was said \
in this conversation, simply don't write it down anywhere. "Don't bring up X" is a \
boundary, not a forget. "Forget it" meaning "never mind" is neither.

summary: two sentences, from {name}'s point of view, on how the conversation went and \
how it ended, with dates written out as above.

fade: if "Fading memories" are listed, rewrite each gist one step vaguer, the way a memory \
blurs: first drop exact numbers, dates and company or place names; then specifics like \
which round or which song; last, keep only the broad shape ("was job-hunting in autumn \
2026"). Keep people's names and the feeling until the last step. Same id, at most 15 \
words. Never add anything new."""


@dataclass(frozen=True)
class Context:
    """What was shown to the model, with the revisions it saw."""

    prompt: str
    note_revisions: dict[int, int]
    thread_revisions: dict[int, int]
    fade_revisions: dict[int, int] = field(default_factory=dict)
    # The memory epoch it was read in, and the boundaries it showed (an echo of a
    # boundary removed meanwhile must not bring it back).
    epoch: int = 0
    boundaries: tuple[str, ...] = ()

    def checks(self) -> dict:
        """What the apply step needs later, without the prompt (no conversation text)."""
        data = asdict(self)
        del data["prompt"]
        return data

    @classmethod
    def from_checks(cls, data: dict) -> "Context":
        def ints(d: dict) -> dict[int, int]:
            return {int(k): int(v) for k, v in d.items()}

        return cls(
            prompt="",
            note_revisions=ints(data["note_revisions"]),
            thread_revisions=ints(data["thread_revisions"]),
            fade_revisions=ints(data["fade_revisions"]),
            epoch=int(data["epoch"]),
            boundaries=tuple(data["boundaries"]),
        )


class Consolidator:
    def __init__(
        self,
        store: Store,
        memory: Memory,
        provider: Provider,
        spending: Spending,
        *,
        tz: ZoneInfo,
        effort: str = "low",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        vectors: Vectors | None = None,
        events: Events | None = None,
        batch: bool = False,
    ) -> None:
        self._batch = batch
        self._events = events or Events()
        self._clock = clock
        self._vectors = vectors
        self._store = store
        self._memory = memory
        self._provider = provider
        self._spending = spending
        self._tz = tz
        self._effort = effort

    async def run(self, job: JobRow) -> None:
        """Job handler for kind 'consolidation'."""
        session = await self._store.get_session(job.session_id or "")
        if session is None:
            log.info("consolidation skipped: the conversation is already gone")
            return
        if session.consolidation in ("done", "skipped"):
            return
        persona = PERSONAS.get(session.persona_id)
        rows = [r for r in await self._store.messages(session.id) if r.content]
        stats = await self._store.session_stats(session.id)
        now = self._clock()
        enabled = await self._memory.enabled(session.persona_id)
        requests = any(r.memory_request for r in rows)

        if persona is None or (not enabled and not requests):
            await self._store.set_consolidation(session.id, "skipped", now)
            self._report(session, "skipped")
            return
        if _small_talk(stats, rows) and not requests:
            await self._store.run(lambda c: _bump_relationship(c, session, stats, now))
            await self._store.set_consolidation(session.id, "skipped", now)
            self._report(session, "skipped")
            return

        context = await self._context(session, persona, rows)
        batched = None
        if self._batch and getattr(self._provider, "supports_batch", False):
            batched = await self._batched(job, session, persona, context)
        if batched is not None:
            result, context = batched
        else:
            result = await call_structured(
                self._provider,
                self._spending,
                Consolidated,
                kind="consolidation",
                system=system_prompt(persona),
                prompt=context.prompt,
                max_tokens=4096,
                effort=self._effort,
                session_id=session.id,
                persona_id=persona.id,
            )
        local_day = (session.ended_at or session.last_active_at).astimezone(self._tz).date()
        applied = await self._store.run(
            lambda c: apply(c, session, stats, result, context, local_day, now)
        )
        if applied.get("dropped"):
            log.info("consolidation dropped: memory was forgotten while it ran")
            self._report(session, "skipped")
            return
        await self._store.set_consolidation(session.id, "done", now)
        log.info("consolidated a conversation: %s", applied)
        self._report(session, "done", applied)
        if self._vectors is not None:
            try:  # embed what changed now, so late recall finds it next time
                await self._vectors.index(persona.id)
            except Exception:
                log.exception("embedding new memories failed; will retry on next search")

    async def _batched(
        self, job: JobRow, session: SessionRow, persona: Persona, context: Context
    ) -> tuple[Consolidated, Context] | None:
        """Submit, or check on, a batched call. Raises PollLater while it runs; None
        means "make a direct call instead"."""
        provider = self._provider
        if job.external_id is None:
            request = WorkerRequest(
                system=system_prompt(persona),
                prompt=context.prompt,
                schema=json_schema(Consolidated),
                max_tokens=4096,
                effort=self._effort,
            )
            try:
                batch_id = await provider.submit_json(request, f"consolidation-{session.id}")
            except ProviderError as exc:
                log.warning("batch submit failed (%s); calling directly", exc.code)
                return None
            payload = json.dumps({"model": provider.model, "context": context.checks()})
            raise PollLater(BATCH_POLL, external_id=batch_id, payload=payload)

        saved = json.loads(job.payload or "{}")
        if saved.get("model") != provider.model or "context" not in saved:
            log.info("memory model changed while batched; calling directly")
            return None
        try:
            raw = await provider.collect_json(job.external_id)
        except ProviderError as exc:
            log.warning("batch failed (%s); calling directly", exc.code)
            return None
        if raw is None:
            raise PollLater(BATCH_POLL)
        try:
            result = Consolidated.model_validate_json(raw.text)
        except ValidationError:
            await self._spending.record(
                "consolidation",
                raw.usage,
                outcome="error",
                error_code="invalid_output",
                effort=self._effort,
                session_id=session.id,
                persona_id=persona.id,
            )
            log.warning("batched consolidation did not validate; calling directly")
            return None
        await self._spending.record(
            "consolidation",
            raw.usage,
            effort=self._effort,
            session_id=session.id,
            persona_id=persona.id,
        )
        return result, Context.from_checks(saved["context"])

    async def failed(self, job: JobRow) -> None:
        """Job failure hook: it won't be remembered after all."""
        session = await self._store.get_session(job.session_id or "")
        if session is not None:
            self._report(session, "failed")

    def _report(self, session: SessionRow, status: str, applied: dict | None = None) -> None:
        """The app event a UI uses for a quiet "✎ Frieren will remember 2 things"."""
        applied = applied or {}
        self._events.publish(
            "consolidation",
            {
                "persona_id": session.persona_id,
                "session_id": session.id,
                "status": status,  # done | skipped | failed
                "added": {
                    "notes": applied.get("notes_added", 0),
                    "threads": applied.get("threads_added", 0),
                    "canon": applied.get("canon", 0),
                },
                "forgot": applied.get("forgot", 0),
            },
        )
        if status == "done" and any(
            applied.get(k)
            for k in ("notes_added", "notes_updated", "threads", "canon", "faded", "forgot")
        ):
            self._events.publish(
                "memory_changed",
                {"persona_id": session.persona_id, "reason": "consolidated", "refs": []},
            )

    async def _context(
        self, session: SessionRow, persona: Persona, rows: list[MessageRow]
    ) -> Context:
        epoch = await self._store.run(lambda c: memory_epoch(c, persona.id))
        user_text = " ".join(r.content for r in rows if r.role == "user")
        related = await self._memory.search(persona.id, fts_query(terms(user_text)), limit=8)
        notes: list[Note] = [n for n, _ in related]
        threads: list[Thread] = await self._memory.threads(persona.id)
        canon = await self._memory.canon(persona.id, limit=8)
        rel = await self._memory.relationship(persona.id)

        started = session.started_at.astimezone(self._tz)
        ended = (session.ended_at or session.last_active_at).astimezone(self._tz)
        lines = [
            f"Conversation date: {started:%A %-d %B %Y} ({self._tz.key}). "
            f"It ran from {started:%-I:%M %p} to {ended:%-I:%M %p}.",
        ]
        lines.append("\nWhat you already remember (use the id to update):")
        lines += [f"- note {n.id} [{n.kind}] {n.gist} — {n.detail}".rstrip(" —") for n in notes]
        if not notes:
            lines.append("- (nothing related)")
        lines.append("\nOpen threads:")
        lines += [
            f"- thread {t.id}{f' (due {t.due_on.isoformat()})' if t.due_on else ''}: {t.summary}"
            for t in threads[:10]
        ]
        if not threads:
            lines.append("- (none)")
        if canon:
            lines.append(f"\nThings {persona.name} has said about themself:")
            lines += [f"- [{c.kind}] {c.content}" for c in canon]
        if rel.support_style != "unknown" or rel.boundaries or rel.nicknames:
            lines.append(
                f"\nRelationship: support style {rel.support_style}; "
                f"nicknames {', '.join(rel.nicknames) or 'none'}; "
                f"boundaries {'; '.join(rel.boundaries) or 'none'}."
            )
        fading = [
            n
            for n in await self._memory.fading(persona.id, self._clock())
            if n.id not in {m.id for m in notes}
        ]
        if fading:
            lines.append(
                "\nFading memories (blurring with time; rewrite each in fade, one step vaguer):"
            )
            lines += [
                f"- fade {n.id} (step {n.gist_rung + 1} of 3): {n.gist}"
                + (f" — {n.detail}" if n.detail else "")
                for n in fading
            ]
        lines.append("\nThe conversation:")
        lines.append(_transcript(rows))
        return Context(
            prompt="\n".join(lines),
            note_revisions={n.id: n.revision for n in notes},
            thread_revisions={t.id: t.revision for t in threads},
            fade_revisions={n.id: n.revision for n in fading},
            epoch=epoch,
            boundaries=rel.boundaries,
        )


def _small_talk(stats: SessionStats, rows: list[MessageRow]) -> bool:
    said = " ".join(r.content for r in rows if r.role == "user")
    return len(terms(said)) < SKIP_BELOW_TERMS and stats.delicate_messages == 0


def _transcript(rows: list[MessageRow]) -> str:
    lines = [
        f"{'them' if r.role == 'user' else 'you'}: {r.content.replace('<split>', ' / ')}"
        for r in rows
    ]
    text = "\n".join(lines)
    if len(text) <= TRANSCRIPT_CHARS:
        return text
    # Keep how it started and how it ended; the middle is what a person blurs first.
    head, tail = text[: TRANSCRIPT_CHARS // 3], text[-(TRANSCRIPT_CHARS * 2 // 3) :]
    return f"{head}\n[… the middle of the conversation is left out …]\n{tail}"


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _bump_relationship(
    conn: sqlite3.Connection, session: SessionRow, stats: SessionStats, now: datetime
) -> None:
    conn.execute(
        "INSERT INTO relationship(persona_id, sessions, exchanges, disclosures, first_met_at, "
        "updated_at) VALUES (?, 1, ?, ?, ?, ?) ON CONFLICT(persona_id) DO UPDATE SET "
        "sessions = sessions + 1, exchanges = exchanges + excluded.exchanges, "
        "disclosures = disclosures + excluded.disclosures, "
        "first_met_at = COALESCE(first_met_at, excluded.first_met_at), "
        "updated_at = excluded.updated_at, revision = revision + 1",
        (
            session.persona_id,
            stats.exchanges,
            stats.delicate_messages,
            _iso(session.started_at),
            _iso(now),
        ),
    )
    rel = read_relationship(conn, session.persona_id)
    ended = session.ended_at or session.last_active_at
    known = (ended - rel.first_met_at).total_seconds() / 86400 if rel.first_met_at else 0.0
    conn.execute(
        "UPDATE relationship SET closeness = ? WHERE persona_id = ?",
        (
            closeness(
                sessions=rel.sessions,
                exchanges=rel.exchanges,
                disclosures=rel.disclosures,
                days_known=known,
            ),
            session.persona_id,
        ),
    )


def _due(text: str | None, local_day: date) -> str | None:
    """A plausible YYYY-MM-DD date, or nothing. A bad date never blocks the rest."""
    if not text or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text.strip()):
        return None
    try:
        due = date.fromisoformat(text.strip())
    except ValueError:
        return None
    if not (local_day - timedelta(days=60) <= due <= local_day + timedelta(days=400)):
        return None
    return due.isoformat()


def apply(
    conn: sqlite3.Connection,
    session: SessionRow,
    stats: SessionStats,
    result: Consolidated,
    context: Context,
    local_day: date,
    now: datetime,
) -> dict:
    """Write a validated result in one transaction. Returns counts of what changed.

    New memories are dated by the conversation, not by when it was consolidated, so a
    backlog worked through after days offline doesn't make old news look fresh."""
    persona_id, ts = session.persona_id, _iso(now)
    happened = _iso(session.ended_at or session.last_active_at)
    if memory_epoch(conn, persona_id) != context.epoch:
        return {"dropped": True}
    changed = {
        "notes_added": 0,
        "notes_updated": 0,
        "threads": 0,
        "threads_added": 0,
        "canon": 0,
        "canon_dropped": 0,
        "faded": 0,
        "forgot": 0,
    }
    changed["forgot"] = _forget(conn, persona_id, result.forget, context)
    # Echoes of boundaries that were shown are not new; one removed meanwhile stays gone.
    shown = {b.casefold() for b in context.boundaries}
    new_boundaries = [b for b in result.relationship.boundaries_add if b.casefold() not in shown]
    if not memory_enabled(conn, persona_id):
        # Memory is off: honour what they asked for in chat, and remember nothing new.
        if new_boundaries:
            conn.execute(
                "INSERT OR IGNORE INTO relationship(persona_id, updated_at) VALUES (?, ?)",
                (persona_id, ts),
            )
            rel = read_relationship(conn, persona_id)
            conn.execute(
                "UPDATE relationship SET boundaries = ?, revision = revision + 1 "
                "WHERE persona_id = ?",
                (json.dumps(_merge(rel.boundaries, new_boundaries, limit=20)), persona_id),
            )
        return changed

    for op in result.notes:
        if not op.gist:
            continue
        salience = min(max(op.salience, 0.0), 1.0)
        if op.op == "update":
            seen = context.note_revisions.get(op.id or -1)
            if seen is None:
                continue  # not a note we showed: an invented or stale id
            cur = conn.execute(
                "UPDATE notes SET kind = ?, gist = ?, detail = ?, salience = MAX(salience, ?), "
                "updated_at = ?, revision = revision + 1 "
                "WHERE id = ? AND persona_id = ? AND revision = ?",
                (op.kind, op.gist, op.detail, salience, ts, op.id, persona_id, seen),
            )
            if cur.rowcount != 1:
                continue
            note_id = op.id
            changed["notes_updated"] += 1
        else:
            note_id = conn.execute(
                "INSERT INTO notes(persona_id, kind, origin, gist, detail, salience, "
                "source_session_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    persona_id,
                    op.kind,
                    op.origin,
                    op.gist,
                    op.detail,
                    salience,
                    session.id,
                    happened,
                    ts,
                ),
            ).lastrowid
            changed["notes_added"] += 1
        for entity in op.entities:
            if not entity.name:
                continue
            conn.execute(
                "INSERT INTO entities(persona_id, kind, name, relation, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(persona_id, name) DO UPDATE SET "
                "relation = COALESCE(entities.relation, excluded.relation), "
                "updated_at = excluded.updated_at",
                (persona_id, entity.kind, entity.name, entity.relation, ts, ts),
            )
            entity_id = conn.execute(
                "SELECT id FROM entities WHERE persona_id = ? AND name = ?",
                (persona_id, entity.name),
            ).fetchone()[0]
            conn.execute(
                "INSERT OR IGNORE INTO note_entities(note_id, entity_id) VALUES (?, ?)",
                (note_id, entity_id),
            )
        reindex_note(conn, note_id)

    for op in result.threads:
        due = _due(op.due_on, local_day)
        if op.op == "add":
            if not op.summary:
                continue
            conn.execute(
                "INSERT INTO threads(persona_id, summary, due_on, source_session_id, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (persona_id, op.summary, due, session.id, happened, ts),
            )
            changed["threads_added"] += 1
        else:
            seen = context.thread_revisions.get(op.id or -1)
            if seen is None:
                continue
            status = {"resolve": "resolved", "dismiss": "dismissed"}.get(op.op)
            cur = conn.execute(
                "UPDATE threads SET summary = COALESCE(NULLIF(?, ''), summary), "
                "due_on = COALESCE(?, due_on), outcome = COALESCE(?, outcome), "
                "status = COALESCE(?, CASE WHEN ? IS NOT NULL THEN 'open' ELSE status END), "
                "updated_at = ?, revision = revision + 1 "
                "WHERE id = ? AND persona_id = ? AND revision = ?",
                (op.summary, due, op.outcome, status, due, ts, op.id, persona_id, seen),
            )
            if cur.rowcount != 1:
                continue
        changed["threads"] += 1

    known = {
        r[0].casefold()
        for r in conn.execute("SELECT content FROM canon WHERE persona_id = ?", (persona_id,))
    }
    persona = PERSONAS.get(persona_id)
    about_them = _note_terms(result, persona.name if persona else "")
    for item in result.canon:
        if _echoes_them(item.content, about_them):
            changed["canon_dropped"] += 1
            continue
        if item.content and item.content.casefold() not in known:
            conn.execute(
                "INSERT INTO canon(persona_id, kind, content, source_session_id, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (persona_id, item.kind, item.content, session.id, happened),
            )
            known.add(item.content.casefold())
            changed["canon"] += 1

    for item in result.fade:
        seen = context.fade_revisions.get(item.id)
        if seen is None or not item.gist:
            continue
        # One rung vaguer. From rung 2 the specifics are gone for good.
        cur = conn.execute(
            "UPDATE notes SET gist = ?, gist_rung = gist_rung + 1, "
            "detail = CASE WHEN gist_rung + 1 >= 2 THEN '' ELSE detail END, "
            "updated_at = ?, revision = revision + 1 "
            "WHERE id = ? AND persona_id = ? AND revision = ? AND gist_rung < 3",
            (item.gist, ts, item.id, persona_id, seen),
        )
        if cur.rowcount == 1:
            reindex_note(conn, item.id)
            changed["faded"] += 1

    _bump_relationship(conn, session, stats, now)
    rel = read_relationship(conn, persona_id)
    nicknames = _merge(rel.nicknames, result.relationship.nicknames_add, limit=5)
    boundaries = _merge(rel.boundaries, new_boundaries, limit=20)
    style = result.relationship.support_style
    conn.execute(
        "UPDATE relationship SET support_style = ?, nicknames = ?, boundaries = ?, "
        "last_summary = COALESCE(NULLIF(?, ''), last_summary), "
        "last_summary_at = CASE WHEN ? != '' THEN ? ELSE last_summary_at END "
        "WHERE persona_id = ?",
        (
            style if style and style != "unknown" else rel.support_style,
            json.dumps(nicknames),
            json.dumps(boundaries),
            result.summary,
            result.summary,
            _iso(session.ended_at or session.last_active_at),
            persona_id,
        ),
    )
    return changed


def _forget(conn: sqlite3.Connection, persona_id: str, forget: ForgetOut, context: Context) -> int:
    """What they asked to forget in chat, among the memories that were shown. One edited
    since (in the UI) is left alone: the newer word wins."""
    notes = [
        i
        for i in forget.notes
        if i in context.note_revisions
        and conn.execute(
            "SELECT 1 FROM notes WHERE id = ? AND revision = ?", (i, context.note_revisions[i])
        ).fetchone()
    ]
    gone = len(delete_notes(conn, persona_id, notes))
    for thread_id in forget.threads:
        seen = context.thread_revisions.get(thread_id)
        if seen is not None:
            gone += conn.execute(
                "DELETE FROM threads WHERE id = ? AND persona_id = ? AND revision = ?",
                (thread_id, persona_id, seen),
            ).rowcount
    return gone


# Words that say what kind of thing a fact is, not which: "favourite colour" can be both
# the character's and theirs. Only the specific words (teal, Razorpay) give a note away.
_GENERIC = frozenset(
    """
    favourite favorite colour color food foods music song songs movie movies film films book
    books show shows game games sport sports drink drinks place places thing things like likes
    love loves hate hates prefer prefers think thinks best worst always never really time
    said says told tells remember remembers
    """.split()
)
_MENTIONS_THEM = re.compile(r"\b(the user|user's|users|the person|the human)\b", re.IGNORECASE)


def _note_terms(result: Consolidated, persona_name: str) -> set[str]:
    """Specific words from what this conversation taught about them."""
    text = " ".join(
        f"{n.gist} {n.detail} {' '.join(e.name for e in n.entities)}" for n in result.notes
    )
    text += " " + " ".join(t.summary for t in result.threads)
    own = set(terms(persona_name))
    return {w for w in terms(text, limit=200) if len(w) >= 4} - _GENERIC - own


def _echoes_them(content: str, about_them: set[str]) -> bool:
    """Canon sits in every prompt and never fades, so a line that carries their details
    would defeat forgetting. Such lines are dropped; the notes keep the facts."""
    if _MENTIONS_THEM.search(content):
        return True
    return bool(set(terms(content, limit=200)) & about_them)


def _merge(existing: tuple[str, ...], new: list[str], *, limit: int) -> list[str]:
    seen = {e.casefold() for e in existing}
    merged = list(existing)
    for item in new:
        if item and item.casefold() not in seen:
            merged.append(item)
            seen.add(item.casefold())
    return merged[-limit:]
