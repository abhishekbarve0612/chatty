"""Turn handling: one active reply at a time, streamed as ordered events."""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from chatty import care, mood
from chatty.config import Settings
from chatty.controls import Controls, check_persona, forget_everything
from chatty.embeddings import Vectors
from chatty.errors import TurnRejected
from chatty.events import Events
from chatty.jobs import JobRunner
from chatty.languages import DEFAULT_LANGUAGE_ID, LANGUAGES, Language
from chatty.late import DeepRecall, LateRecall, still_fits
from chatty.markup import MarkupParser, Piece, render
from chatty.memory import Memory
from chatty.personas import DEFAULT_PERSONA_ID, PERSONAS, Persona
from chatty.pricing import UsagePart
from chatty.prompt import (
    BoardItem,
    VolatileContext,
    history,
    load_board,
    previous_tail,
    slow_system,
    stable_system,
    trim_cut,
)
from chatty.prompt import volatile_system as build_volatile
from chatty.providers.base import Provider, ProviderError, SpeakerRequest
from chatty.recall import Recall, used_refs
from chatty.retention import retention_for
from chatty.rhythm import analyse_turn, wake_hint
from chatty.spending import Spending
from chatty.store import MessageRow, SessionRow, Store

log = logging.getLogger(__name__)

THOUGHT_MODES = ("tap", "hidden")
COST_DISPLAYS = ("reply", "total", "off")
_LAST_SEEN = "last_seen_at"


@dataclass
class Turn:
    id: str
    events: asyncio.Queue[dict[str, Any] | None] = field(default_factory=asyncio.Queue)
    task: asyncio.Task[None] | None = None
    seq: int = 0
    finished: bool = False

    def put(self, kind: str, **data: Any) -> None:
        self.seq += 1
        self.events.put_nowait({"type": kind, "turn_id": self.id, "seq": self.seq, **data})

    async def stream(self) -> AsyncIterator[dict[str, Any]]:
        while (event := await self.events.get()) is not None:
            yield event


class Conversation:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        provider: Provider,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        jobs: JobRunner | None = None,
        careful: Provider | None = None,
        vectors: Vectors | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._provider = provider
        self._clock = clock
        # Without a job runner (some tests), conversations end without being remembered.
        self._jobs = jobs
        # Replies to crisis messages; the speaker unless a careful model is configured.
        self._careful = careful or provider
        self.memory = Memory(store)
        self.recall = Recall(self.memory)
        # Late recall by meaning, when embeddings are available.
        self.deep = DeepRecall(self.memory, vectors) if vectors is not None else None
        self._late: dict[str, LateRecall] = {}
        self._late_used: dict[str, int] = {}
        self._background: set[asyncio.Task] = set()
        self._tz = ZoneInfo(settings.timezone)
        self._admission = asyncio.Lock()
        self._active: Turn | None = None
        self.events = Events()
        self.spending = Spending(
            store, tz=self._tz, clock=clock, demo=provider.name == "fake", events=self.events
        )
        self.controls = Controls(
            store, self.memory, self.events, clock=clock, tz=self._tz, on_change=self._invalidate
        )

    # settings

    async def persona(self) -> Persona:
        persona_id = await self._store.get_setting("persona_id") or DEFAULT_PERSONA_ID
        return PERSONAS.get(persona_id, PERSONAS[DEFAULT_PERSONA_ID])

    async def thoughts_mode(self) -> str:
        return await self._store.get_setting("thoughts_display") or "tap"

    async def cost_display(self) -> str:
        return await self._store.get_setting("cost_display") or "total"

    async def language(self) -> Language:
        language_id = await self._store.get_setting("language") or DEFAULT_LANGUAGE_ID
        return LANGUAGES.get(language_id, LANGUAGES[DEFAULT_LANGUAGE_ID])

    async def update_settings(
        self,
        *,
        persona_id: str | None = None,
        thoughts_display: str | None = None,
        cost_display: str | None = None,
        language: str | None = None,
    ) -> None:
        if persona_id is not None and persona_id not in PERSONAS:
            raise TurnRejected("unknown_persona", "No character with that id.", 422)
        if thoughts_display is not None and thoughts_display not in THOUGHT_MODES:
            raise TurnRejected("bad_setting", "thoughts_display must be tap or hidden.", 422)
        if cost_display is not None and cost_display not in COST_DISPLAYS:
            raise TurnRejected("bad_setting", "cost_display must be reply, total or off.", 422)
        if language is not None and language not in LANGUAGES:
            choices = ", ".join(LANGUAGES)
            raise TurnRejected("bad_setting", f"language must be one of: {choices}.", 422)
        async with self._admission:
            if persona_id is not None and persona_id != (await self.persona()).id:
                await self._cancel_active()
                session = await self._store.active_session()
                if session is not None:
                    await self._end(session)
                await self._store.set_setting("persona_id", persona_id)
            if thoughts_display is not None:
                await self._store.set_setting("thoughts_display", thoughts_display)
            if cost_display is not None:
                await self._store.set_setting("cost_display", cost_display)
            if language is not None:
                # Takes effect from the next reply; the conversation carries on.
                await self._store.set_setting("language", language)

    # sessions

    async def _current_session(self, now: datetime) -> SessionRow | None:
        """The ongoing conversation, closing it first if it has gone quiet too long."""
        session = await self._store.active_session()
        if session is None:
            return None
        # A retired saved persona must never lend its transcript to the fallback.
        if session.persona_id != (await self.persona()).id:
            await self._end(session)
            return None
        gap = now - session.last_active_at
        if gap.total_seconds() >= self._settings.session_gap_minutes * 60:
            await self._end(session)
            return None
        return session

    async def _end(self, session: SessionRow) -> None:
        stats = await self._store.session_stats(session.id)
        retention = retention_for(stats, max_hours=self._settings.max_retention_hours)
        await self._store.end_session(session.id, retention)
        log.info("conversation ended: tier=%s depth=%.2f", retention.tier, retention.depth)
        if self._jobs is None:
            return
        # With memory off, a conversation is only consolidated for what they asked in it
        # ("forget that", "don't bring up my dad").
        if not await self.memory.enabled(session.persona_id) and not any(
            r.memory_request for r in await self._store.messages(session.id)
        ):
            return
        await self._store.set_consolidation(session.id, "pending", self._clock())
        await self._jobs.enqueue(
            "consolidation",
            f"consolidation:{session.id}",
            session_id=session.id,
            persona_id=session.persona_id,
        )

    async def dismiss_care(self, notice_id: int) -> dict[str, Any] | None:
        row = await self._store.dismiss_care_notice(notice_id, self._clock())
        if row is None:
            return None
        self.events.publish("care_notice_dismissed", {"id": notice_id})
        return _public_notice(row, self._settings.region)

    # memory controls

    def _invalidate(self, persona_id: str, refs: set[str] | None) -> None:
        """Memory changed: a memory held for the next turn (late recall) may be stale.
        Boards are built fresh each turn, so nothing else is cached."""
        for session_id, late in list(self._late.items()):
            if refs is None or late.item.ref in refs:
                del self._late[session_id]

    async def forget_everything(self, persona_id: str) -> dict[str, Any]:
        """Forget everything about them with this character, including the transcripts
        of its conversations (the current one too). Spend totals are kept: they hold no
        text."""
        check_persona(persona_id)
        async with self._admission:
            active = await self._store.active_session()
            if active is not None and active.persona_id == persona_id:
                await self._cancel_active()

            def q(conn):
                counts = forget_everything(conn, persona_id)
                counts["conversations"] = conn.execute(
                    "DELETE FROM sessions WHERE persona_id = ?", (persona_id,)
                ).rowcount
                return counts

            counts = await self._store.run(q)
            self._late.clear()
            self._late_used.clear()
        self.controls.changed(persona_id, "forgot_everything")
        return {"persona_id": persona_id, "forgot": counts}

    async def end_conversation(self) -> None:
        async with self._admission:
            await self._cancel_active()
            session = await self._store.active_session()
            if session is not None:
                await self._end(session)

    async def sweep(self) -> None:
        """Close quiet conversations and forget transcripts past their retention window."""
        now = self._clock()
        async with self._admission:
            cutoff = now.timestamp() - self._settings.session_gap_minutes * 60
            for session in await self._store.idle_sessions(datetime.fromtimestamp(cutoff, UTC)):
                if self._active is None or self._active.finished:
                    await self._end(session)
            purged = await self._store.purge_expired(now)
            if purged:
                log.info("forgot %d expired transcript(s)", purged)
            archived = await self.memory.archive_stale_threads(now, now.astimezone(self._tz).date())
            if archived:
                log.info("archived %d stale thread(s)", archived)

    async def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        session = await self._current_session(now)
        rows = await self._store.messages(session.id) if session else []
        costs = await self._store.message_costs(session.id) if session else {}
        persona = await self.persona()
        return {
            "session_id": session.id if session else None,
            "messages": [_public_message(r, costs.get(r.id)) for r in rows],
            "persona_id": persona.id,
            "thoughts_display": await self.thoughts_mode(),
            "cost_display": await self.cost_display(),
            "language": (await self.language()).id,
            "languages": [
                {"id": lang.id, "name": lang.name, "description": lang.description}
                for lang in LANGUAGES.values()
            ],
            "spending": await self.spending.totals(session.id if session else None, persona.id),
            "memory": {
                **await self.memory.counts(persona.id),
                "closeness_level": (await self.memory.relationship(persona.id)).level,
            },
            "care_notices": [
                _public_notice(n, self._settings.region)
                for n in (await self._store.care_notices(session.id) if session else [])
            ],
            "max_message_chars": self._settings.max_message_chars,
            "history": {
                "session_gap_minutes": self._settings.session_gap_minutes,
                "max_retention_hours": self._settings.max_retention_hours,
            },
            "personas": [
                {"id": p.id, "name": p.name, "tagline": p.tagline} for p in PERSONAS.values()
            ],
        }

    # turns

    async def start_turn(self, message: str) -> Turn:
        text = message.strip()
        if not text:
            raise TurnRejected("empty_message", "Say something first.", 422)
        if len(text) > self._settings.max_message_chars:
            raise TurnRejected(
                "message_too_long",
                f"Messages can be up to {self._settings.max_message_chars} characters.",
                413,
            )

        async with self._admission:
            # A new message interrupts whatever the character was still saying.
            await self._cancel_active()
            now = self._clock()
            persona = await self.persona()
            session = await self._current_session(now)
            previous = None if session else await self._store.latest_ended_session(persona.id)
            if session is None:
                session = await self._store.open_session(uuid.uuid4().hex, persona.id, now)

            rows = await self._store.messages(session.id)
            replies = [r for r in rows if r.role == "assistant"]
            signals = analyse_turn(
                text,
                [r.content for r in replies[-6:]],
                [bool(r.thought) for r in replies[-10:]],
                persona,
            )
            mood_line = None
            if self._settings.mood:
                current_mood = mood.settle(await self.memory.mood(persona.id), persona.id, now)
                current_mood = mood.nudge(current_mood, text, delicate=signals.delicate)
                await self.memory.set_mood(persona.id, current_mood)
                mood_line = mood.describe(current_mood, persona.id)
            early_care = care.from_message(text, crisis=signals.crisis)
            careful = signals.crisis or (early_care is not None and early_care.level == "urgent")
            last_seen_key = f"{_LAST_SEEN}:{persona.id}"
            last_seen = await self._store.get_setting(last_seen_key)
            await self._store.add_message(
                session.id,
                "user",
                text,
                now,
                delicate=signals.delicate,
                memory_request=signals.memory_request,
            )
            await self._store.touch_session(session.id, now)
            await self._store.set_setting(last_seen_key, now.isoformat())

            # Memory off: nothing remembered is brought up. Boundaries and what the
            # character said about itself still hold.
            remembering = await self.memory.enabled(persona.id)
            tail: list[MessageRow] = []
            if previous is not None and remembering:
                tail = previous_tail(await self._store.messages(previous.id))
            local = now.astimezone(self._tz)
            since_last = (now - datetime.fromisoformat(last_seen)) if last_seen else None
            relationship = await self.memory.relationship(persona.id)
            items: list[BoardItem] = []
            # Asked to forget something or drop a subject: just acknowledge, recall nothing.
            if remembering and not signals.memory_request:
                board = await self.recall.board(
                    persona.id,
                    text,
                    recent=[r.content for r in rows if r.role == "user"][-2:],
                    now=now,
                    today=local.date(),
                    first_message=not rows,
                    closeness=relationship.level,
                )
                # Hand-seeded notes (data/on_my_mind.json) still work, after recalled ones.
                items = [*board.items, *load_board(self._settings.board_path)][:5]
            user_turn = sum(1 for r in rows if r.role == "user") + 1
            late = self._late.pop(session.id, None)
            if late is not None and (
                not remembering
                or signals.memory_request
                or not await self._still_remembered(late.item)
                or any(i.ref == late.item.ref for i in items)
                or not still_fits(
                    late,
                    text,
                    turn=user_turn,
                    last_used_turn=self._late_used.get(session.id),
                    delicate=signals.delicate,
                )
            ):
                late = None
            if late is not None:
                self._late_used[session.id] = user_turn
            canon = await self.memory.canon(persona.id)
            current = await self._store.messages(session.id)
            context = VolatileContext(
                now_local=local,
                since_last_chat=since_last,
                mid_conversation=bool(rows),
                board=items,
                previous_tail=tail,
                previous_ended=previous.ended_at if previous else None,
                hints=tuple(
                    h
                    for h in (
                        wake_hint(since_last, mid_conversation=bool(rows)),
                        *signals.hints,
                    )
                    if h
                ),
                mood=mood_line,
                late=late.item if late else None,
                last_summary=relationship.last_summary if remembering else None,
                last_summary_at=relationship.last_summary_at,
                fold=session.fold_text,
            )
            request = SpeakerRequest(
                stable_system=stable_system(persona, await self.language()),
                slow_system=slow_system(
                    sessions=relationship.sessions if remembering else 0,
                    first_met=relationship.first_met_at if remembering else None,
                    support_style=relationship.support_style if remembering else "unknown",
                    nicknames=relationship.nicknames if remembering else (),
                    boundaries=relationship.boundaries,
                    canon=[c.content for c in canon],
                    closeness=relationship.level if remembering else "new",
                ),
                volatile_system=build_volatile(context),
                messages=history(current, self._settings.recent_context_chars),
                max_tokens=self._settings.max_output_tokens,
                effort=self._settings.careful_effort if careful else self._settings.effort,
            )
            await self._maybe_fold(session, current)
            reply_id = await self._store.add_message(session.id, "assistant", "", now)

            turn = Turn(id=uuid.uuid4().hex)
            turn.put("accepted", session_id=session.id, memory_request=signals.memory_request)
            turn.task = asyncio.create_task(
                self._generate(
                    turn,
                    request,
                    session.id,
                    persona.id,
                    reply_id,
                    [*items, late.item] if late else items,
                    care_signal=early_care,
                    provider=self._careful if careful else self._provider,
                )
            )
            self._active = turn
            if (
                self.deep is not None
                and remembering
                and not (signals.crisis or signals.memory_request)
            ):
                self._search_late(
                    session.id, persona.id, text, {i.ref for i in items if i.ref}, user_turn, now
                )
            return turn

    async def _still_remembered(self, item: BoardItem) -> bool:
        """A held memory may have been deleted since it surfaced."""
        kind, _, raw = (item.ref or "").partition(":")
        return kind == "note" and await self.memory.note(int(raw)) is not None

    def _search_late(
        self,
        session_id: str,
        persona_id: str,
        text: str,
        exclude: set[str],
        turn: int,
        now: datetime,
    ) -> None:
        """Search by meaning in the background; whatever surfaces waits for the next turn."""

        async def run() -> None:
            try:
                found = await self.deep.search(
                    persona_id, text, exclude=exclude, turn=turn, now=now
                )
            except Exception:
                log.exception("late recall failed")
                return
            if found is not None:
                self._late[session_id] = found

        task = asyncio.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def settle(self) -> None:
        """Wait for background recall to finish (tests and evals, between turns)."""
        while self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)

    async def _maybe_fold(self, session: SessionRow, rows: list[MessageRow]) -> None:
        """Once a conversation outgrows the history budget, fold what fell out of it."""
        cut = trim_cut(rows, self._settings.recent_context_chars)
        if self._jobs is None or cut is None or (session.fold_upto or 0) >= cut:
            return
        await self._jobs.enqueue(
            "gist_fold",
            f"gist_fold:{session.id}:{cut}",
            session_id=session.id,
            persona_id=session.persona_id,
        )

    async def stop(self, turn_id: str) -> bool:
        async with self._admission:
            if self._active is None or self._active.id != turn_id:
                return False
            await self._cancel_active()
            return True

    async def shutdown(self) -> None:
        async with self._admission:
            await self._cancel_active()
        for task in list(self._background):
            task.cancel()
        await asyncio.gather(*list(self._background), return_exceptions=True)

    async def _cancel_active(self) -> None:
        turn = self._active
        self._active = None
        if turn is None or turn.task is None or turn.task.done():
            return
        turn.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await turn.task

    async def _generate(
        self,
        turn: Turn,
        request: SpeakerRequest,
        session_id: str,
        persona_id: str,
        reply_id: int,
        board: list[BoardItem] | None = None,
        *,
        care_signal: care.Signal | None = None,
        provider: Provider | None = None,
    ) -> None:
        parser = MarkupParser()
        pieces: list[Piece] = []
        shown: care.Signal | None = None
        usage: tuple[UsagePart, ...] = ()
        started = time.monotonic()

        def emit(new: list[Piece]) -> None:
            for piece in new:
                pieces.append(piece)
                if piece.kind == "thought":
                    turn.put("thought_delta", text=piece.text)
                elif piece.kind == "thought_done":
                    turn.put("thought_done")
                elif piece.kind == "bubble":
                    turn.put("bubble_start")
                elif piece.kind == "text":
                    turn.put("text_delta", text=piece.text)
                elif piece.kind == "reaction":
                    turn.put("reaction", emoji=piece.text)
                # "care" pieces are read at the end; they are never shown as text.

        async def save(*, interrupted: bool, discard: bool = False) -> None:
            content = "" if discard else render(pieces, include_thoughts=False)
            thought = "".join(p.text for p in pieces if p.kind == "thought").strip() or None
            await self._store.finish_message(
                reply_id, content, None if discard else thought, interrupted
            )
            await self._store.touch_session(session_id, self._clock())

        async def receipt(outcome: str, error_code: str | None = None) -> dict[str, Any]:
            """Every reply ends with what it cost and the updated running totals."""
            recorded = await self.spending.record(
                "reply",
                usage,
                outcome=outcome,
                error_code=error_code,
                duration_ms=round((time.monotonic() - started) * 1000),
                effort=request.effort,
                session_id=session_id,
                persona_id=persona_id,
                message_id=reply_id,
            )
            return {
                "cost": {**recorded.cost.as_dict(), "call_id": recorded.id},
                "spending": await self.spending.totals(session_id, persona_id),
            }

        async def offer_care(signal: care.Signal | None) -> None:
            nonlocal shown
            if signal is None or not signal.outranks(shown):
                return
            now = self._clock()
            earlier = [
                care.Shown(n["level"], n["category"], datetime.fromisoformat(n["created_at"]))
                for n in await self._store.care_notices(session_id)
            ]
            shown = signal
            if not care.should_show(signal, earlier, now):
                return
            notice_id = await self._store.add_care_notice(
                session_id, reply_id, signal.level, signal.category, now
            )
            turn.put(
                "care_notice",
                id=notice_id,
                message_id=reply_id,
                **care.notice(signal, self._settings.region),
            )

        try:
            # A signal from their message shows at once, before the reply arrives.
            await offer_care(care_signal)
            async for event in (provider or self._provider).stream(request):
                if event.kind == "text":
                    emit(parser.feed(event.text))
                elif event.kind == "usage":
                    usage = event.usage
                elif event.kind == "declined":
                    usage = event.usage
                    await save(interrupted=True, discard=True)
                    turn.put(
                        "error",
                        code="declined",
                        message="That reply couldn't be completed.",
                        retryable=False,
                        discard=True,
                        **await receipt("declined", "declined"),
                    )
                    return
                elif event.kind == "done":
                    usage = event.usage
                    emit(parser.close())
                    await save(interrupted=False)
                    refs = await self._note_recall(board or [], pieces, reply_id)
                    await offer_care(
                        care.strongest(
                            *(care.parse_tag(p.text) for p in pieces if p.kind == "care")
                        )
                    )
                    turn.put("completed", memory_refs=refs, **await receipt("completed"))
                    return
            raise ProviderError("stream_ended", "The reply ended unexpectedly.", retryable=True)
        except asyncio.CancelledError:
            emit(parser.close())

            async def wrap_up() -> dict[str, Any]:
                await save(interrupted=True)
                return await receipt("stopped")

            turn.put("stopped", **await asyncio.shield(wrap_up()))
            raise
        except ProviderError as exc:
            emit(parser.close())
            await save(interrupted=True)
            turn.put(
                "error",
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
                **await receipt("error", exc.code),
            )
        except Exception:
            log.exception("reply generation failed")
            emit(parser.close())
            await save(interrupted=True)
            turn.put(
                "error",
                code="internal",
                message="Something went wrong.",
                retryable=True,
                **await receipt("error", "internal"),
            )
        finally:
            turn.finished = True
            turn.events.put_nowait(None)

    async def _note_recall(
        self, board: list[BoardItem], pieces: list[Piece], reply_id: int
    ) -> list[str]:
        """Which memories the finished reply brought up; those stay fresh (reconsolidation)."""
        refs = used_refs(board, render(pieces, include_thoughts=False))
        if refs:
            await self.memory.mark_recalled(refs, self._clock())
            await self._store.set_memory_refs(reply_id, refs)
        return refs


def _public_notice(row: dict, region: str) -> dict[str, Any]:
    signal = care.Signal(row["level"], row["category"])
    return {
        "id": row["id"],
        "message_id": row["message_id"],
        "created_at": row["created_at"],
        "dismissed": row["dismissed_at"] is not None,
        **care.notice(signal, region),
    }


def _public_message(row: MessageRow, cost: dict | None = None) -> dict[str, Any]:
    return {
        "cost": cost,
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "thought": row.thought,
        "interrupted": row.interrupted,
        "created_at": row.created_at.isoformat(),
        "memory_refs": list(row.memory_refs),
        # A request to forget something or drop a subject, applied when the conversation
        # is remembered. Only conversations still in progress are shown here.
        "memory_request": "pending" if row.memory_request else None,
    }
