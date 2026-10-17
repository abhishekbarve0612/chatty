"""One in-process stream of typed app events, for the UI's /api/events.

Events carry ids, counts and states, never conversation or memory text: the UI fetches
what it needs to show. A slow reader skips events rather than holding anything up.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterable
from typing import Any

# usage                  every recorded model call: {call, overall}
# consolidation          a finished conversation was remembered (or not): see Consolidator
# memory_changed         notes, threads, boundaries or settings changed: {persona_id, reason}
# care_notice_dismissed  {id}
TYPES = ("usage", "consolidation", "memory_changed", "care_notice_dismissed")


class Events:
    def __init__(self) -> None:
        self._subscribers: dict[asyncio.Queue, frozenset[str] | None] = {}

    def listening(self, kind: str) -> bool:
        return any(types is None or kind in types for types in self._subscribers.values())

    @contextlib.asynccontextmanager
    async def subscribe(
        self, types: Iterable[str] | None = None
    ) -> AsyncIterator[asyncio.Queue[tuple[str, dict[str, Any]]]]:
        """A queue of (type, data), limited to `types` when given."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers[queue] = frozenset(types) if types is not None else None
        try:
            yield queue
        finally:
            self._subscribers.pop(queue, None)

    def publish(self, kind: str, data: dict[str, Any]) -> None:
        for queue, types in list(self._subscribers.items()):
            if types is None or kind in types:
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait((kind, data))
