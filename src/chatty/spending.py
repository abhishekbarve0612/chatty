"""The app-wide spend ledger: every model call, foreground or background, is recorded here.

Replies record kind "reply". Background work (memory consolidation, recall helpers, life
beats) records its own kind through the same `record` call, so totals always include it.
"""

import logging
from collections.abc import Callable
from datetime import datetime, time
from zoneinfo import ZoneInfo

from chatty.personas import PERSONAS
from chatty.pricing import Cost, UsagePart, price, price_table
from chatty.store import Store

log = logging.getLogger(__name__)

KIND_LABELS = {"reply": "Replies"}


class Spending:
    def __init__(
        self, store: Store, *, tz: ZoneInfo, clock: Callable[[], datetime], demo: bool
    ) -> None:
        self._store = store
        self._tz = tz
        self._clock = clock
        self._demo = demo

    async def record(
        self,
        kind: str,
        usage: tuple[UsagePart, ...],
        *,
        session_id: str | None = None,
        persona_id: str | None = None,
        message_id: int | None = None,
    ) -> Cost:
        cost = price(usage, demo=self._demo)
        try:
            await self._store.record_spend(
                kind,
                cost,
                self._clock(),
                session_id=session_id,
                persona_id=persona_id,
                message_id=message_id,
            )
        except Exception:
            # Losing a ledger row must never break a conversation.
            log.exception("could not record spend")
        return cost

    def _today_start(self) -> str:
        local = self._clock().astimezone(self._tz)
        return (
            datetime.combine(local.date(), time.min, self._tz)
            .astimezone(ZoneInfo("UTC"))
            .isoformat()
        )

    async def totals(self, session_id: str | None, persona_id: str) -> dict:
        """Running totals shown after every reply."""

        async def one(where: str, params: tuple) -> dict:
            rows = await self._store.spend_totals(where=where, params=params)
            return rows[0] if rows else _empty()

        return {
            "conversation": await one("session_id = ?", (session_id,)) if session_id else _empty(),
            "character": await one("persona_id = ?", (persona_id,)),
            "today": await one("created_at >= ?", (self._today_start(),)),
            "all_time": await one("1 = 1", ()),
            "demo": self._demo,
        }

    async def report(self, session_id: str | None, persona_id: str) -> dict:
        """Everything the spending sheet shows."""
        by_character = await self._store.spend_totals(group_by="persona_id")
        by_kind = await self._store.spend_totals(group_by="kind")
        by_model = await self._store.spend_totals(group_by="model")
        for row in by_character:
            persona = PERSONAS.get(row["key"] or "")
            row["label"] = persona.name if persona else "Other"
        for row in by_kind:
            row["label"] = KIND_LABELS.get(row["key"], str(row["key"]).replace("_", " ").title())
        return {
            "totals": await self.totals(session_id, persona_id),
            "conversation_calls": await self._store.spend_rows(session_id) if session_id else [],
            "by_character": by_character,
            "by_kind": by_kind,
            "by_model": by_model,
            "prices": price_table(),
        }


def _empty() -> dict:
    return {
        "key": None,
        "calls": 0,
        "usd": 0.0,
        "uncached_usd": 0.0,
        "incomplete": 0,
        "input_tokens": 0,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
    }
