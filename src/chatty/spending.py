"""The app-wide LLM call log: every request to a model, foreground or background.

Each call is stored with its kind, outcome, timing, token counts and estimated cost (no
prompt or reply text). Replies record themselves in conversation.py. Background jobs
wrap their model call in `track`, which records it even when the job fails:

    async with spending.track("consolidation", session_id=sid) as call:
        result = await provider.complete(...)
        call.usage = result.usage

Everything recorded is published to live subscribers, so a UI can show spend as it
happens, including work nobody is looking at.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from chatty.personas import persona_name
from chatty.pricing import Cost, UsagePart, price, price_table
from chatty.store import CallEntry, CallFilter, Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class KindInfo:
    label: str
    background: bool
    description: str


# Known kinds of model call. Planned kinds are listed so their labels are stable once the
# work exists; a kind not listed here is treated as background work.
KINDS: dict[str, KindInfo] = {
    "reply": KindInfo("Replies", False, "A character answering a message you sent."),
    "consolidation": KindInfo(
        "Memory consolidation", True, "Turning a finished conversation into lasting memories."
    ),
    "gist_fold": KindInfo(
        "Conversation summaries", True, "Folding the start of a long conversation into a gist."
    ),
    "life_beat": KindInfo(
        "Character life updates", True, "Small happenings in a character's life between chats."
    ),
    "eval_judge": KindInfo(
        "Eval grading", True, "Grading test conversations (python -m chatty.evals --live)."
    ),
}


def kind_info(kind: str) -> KindInfo:
    return KINDS.get(kind) or KindInfo(kind.replace("_", " ").capitalize(), True, "")


@dataclass(frozen=True)
class RecordedCall:
    id: int | None  # None if the log could not be written
    cost: Cost


class CallTracker:
    """Collects what a background call learned; `track` records it on exit."""

    def __init__(self) -> None:
        self.usage: tuple[UsagePart, ...] = ()
        self.outcome = "completed"
        self.error_code: str | None = None
        self.effort: str | None = None
        self.recorded: RecordedCall | None = None


class Spending:
    def __init__(
        self, store: Store, *, tz: ZoneInfo, clock: Callable[[], datetime], demo: bool
    ) -> None:
        self._store = store
        self._tz = tz
        self._clock = clock
        self._demo = demo
        self._subscribers: set[asyncio.Queue] = set()

    # recording

    async def record(
        self,
        kind: str,
        usage: tuple[UsagePart, ...],
        *,
        outcome: str = "completed",
        error_code: str | None = None,
        duration_ms: int | None = None,
        effort: str | None = None,
        session_id: str | None = None,
        persona_id: str | None = None,
        message_id: int | None = None,
    ) -> RecordedCall:
        cost = price(usage, demo=self._demo)
        entry = CallEntry(
            kind=kind,
            background=kind_info(kind).background,
            outcome=outcome,
            cost=cost,
            created_at=self._clock(),
            duration_ms=duration_ms,
            effort=effort,
            error_code=error_code,
            session_id=session_id,
            persona_id=persona_id,
            message_id=message_id,
        )
        try:
            call_id = await self._store.record_call(entry)
        except Exception:
            # Losing a log row must never break a conversation or a job.
            log.exception("could not record an LLM call")
            return RecordedCall(None, cost)
        await self._publish(call_id)
        return RecordedCall(call_id, cost)

    @contextlib.asynccontextmanager
    async def track(
        self,
        kind: str,
        *,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> AsyncIterator[CallTracker]:
        """Record one model call made by a background job, whether it succeeds or not."""
        tracker = CallTracker()
        started = time.monotonic()
        try:
            yield tracker
        except asyncio.CancelledError:
            tracker.outcome = "stopped"
            raise
        except Exception as exc:
            tracker.outcome = "error"
            tracker.error_code = tracker.error_code or getattr(exc, "code", type(exc).__name__)
            raise
        finally:
            tracker.recorded = await asyncio.shield(
                self.record(
                    kind,
                    tracker.usage,
                    outcome=tracker.outcome,
                    error_code=tracker.error_code,
                    duration_ms=round((time.monotonic() - started) * 1000),
                    effort=tracker.effort,
                    session_id=session_id,
                    persona_id=persona_id,
                )
            )

    # live feed

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue]:
        """Each recorded call arrives as {"call": ..., "overall": ...}. Slow readers skip."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    async def _publish(self, call_id: int) -> None:
        if not self._subscribers:
            return
        event = {
            "call": _with_labels(await self._store.get_call(call_id)),
            "overall": await self.overall(),
        }
        for queue in list(self._subscribers):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    # reading

    def _offset_minutes(self) -> int:
        offset = self._clock().astimezone(self._tz).utcoffset() or timedelta()
        return int(offset.total_seconds() // 60)

    def _today_start(self) -> datetime:
        local = self._clock().astimezone(self._tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0)

    async def _one(self, filters: CallFilter) -> dict:
        rows = await self._store.call_totals(filters)
        return rows[0] if rows else _empty()

    async def overall(self) -> dict:
        """App-wide totals, split into direct replies and background work."""
        return {
            "all": await self._one(CallFilter()),
            "foreground": await self._one(CallFilter(background=False)),
            "background": await self._one(CallFilter(background=True)),
            "today": await self._one(CallFilter(since=self._today_start())),
        }

    async def totals(self, session_id: str | None, persona_id: str) -> dict:
        """Running totals sent with every reply."""
        return {
            "conversation": await self._one(CallFilter(session_id=session_id))
            if session_id
            else _empty(),
            "character": await self._one(CallFilter(persona_id=persona_id)),
            "today": await self._one(CallFilter(since=self._today_start())),
            "all_time": await self._one(CallFilter()),
            "background": await self._one(CallFilter(background=True)),
            "demo": self._demo,
        }

    async def summary(
        self, *, since: datetime | None = None, until: datetime | None = None, days: int = 30
    ) -> dict:
        """The whole picture: how many calls of each kind, and what they cost."""
        window = CallFilter(since=since, until=until)

        async def grouped(by: str) -> list[dict]:
            return await self._store.call_totals(
                window, group_by=by, day_offset_minutes=self._offset_minutes()
            )

        by_kind = await grouped("kind")
        for row in by_kind:
            info = kind_info(row["key"])
            row.update(label=info.label, background=info.background, description=info.description)
        by_character = await grouped("persona_id")
        for row in by_character:
            row["label"] = persona_name(row["key"]) or "No character"
        recent = CallFilter(
            since=since or self._today_start() - timedelta(days=days - 1), until=until
        )
        by_day = await self._store.call_totals(
            recent, group_by="day", day_offset_minutes=self._offset_minutes()
        )
        return {
            "generated_at": self._clock().isoformat(),
            "timezone": str(self._tz),
            "window": {
                "since": since.isoformat() if since else None,
                "until": until.isoformat() if until else None,
            },
            "demo": self._demo,
            "overall": await self._one(window),
            "foreground": await self._one(CallFilter(background=False, since=since, until=until)),
            "background": await self._one(CallFilter(background=True, since=since, until=until)),
            "by_kind": by_kind,
            "by_outcome": await grouped("outcome"),
            "by_model": await grouped("model"),
            "by_character": by_character,
            "by_day": by_day,
            "kinds": {
                kind: {"label": i.label, "background": i.background, "description": i.description}
                for kind, i in KINDS.items()
            },
            "prices": price_table(),
        }

    async def calls(
        self, filters: CallFilter, *, limit: int = 50, before_id: int | None = None
    ) -> dict:
        rows = await self._store.list_calls(filters, limit=limit + 1, before_id=before_id)
        page = [_with_labels(row) for row in rows[:limit]]
        return {
            "items": page,
            "next_before_id": page[-1]["id"] if len(rows) > limit else None,
        }

    async def call(self, call_id: int) -> dict | None:
        row = await self._store.get_call(call_id)
        return _with_labels(row) if row else None

    async def report(self, session_id: str | None, persona_id: str) -> dict:
        """The conversation-focused view used by the built-in Spending sheet."""
        summary = await self.summary()
        return {
            "totals": await self.totals(session_id, persona_id),
            "conversation_calls": await self._store.spend_rows(session_id) if session_id else [],
            "by_character": summary["by_character"],
            "by_kind": summary["by_kind"],
            "by_model": summary["by_model"],
            "prices": summary["prices"],
        }


def _with_labels(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        **row,
        "kind_label": kind_info(row["kind"]).label,
        "persona_name": persona_name(row.get("persona_id")),
    }


def _empty() -> dict:
    return {
        "key": None,
        "calls": 0,
        "usd": 0.0,
        "uncached_usd": 0.0,
        "saved_usd": 0.0,
        "avg_usd": 0.0,
        "incomplete": 0,
        "completed": 0,
        "stopped": 0,
        "failed": 0,
        "input_tokens": 0,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "avg_duration_ms": None,
        "first_at": None,
        "last_at": None,
    }
