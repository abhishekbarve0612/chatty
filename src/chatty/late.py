"""Late recall: "oh wait, that reminds me…"

While a reply streams, a slower search by meaning (embeddings) runs in the background on
what they just said. A strong match that wasn't already on this turn's board is held
for the next turn, where the character may bring it up, the way a memory surfaces a
beat after the conversation passed it. The reply never waits for this search.

It stays charming by being rare and timely: at most once every LATE_EVERY turns, only
on the very next turn, and dropped if that turn is a goodbye, a delicate moment, or has
moved to another subject.
"""

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

from chatty.embeddings import Vectors, rule_for
from chatty.memory import Memory
from chatty.prompt import BoardItem
from chatty.recall import terms

log = logging.getLogger(__name__)

LATE_EVERY = 6


@dataclass(frozen=True)
class LateRecall:
    item: BoardItem
    turn: int  # the user turn whose message brought it up
    cue: frozenset[str]  # that message's content words


class DeepRecall:
    def __init__(self, memory: Memory, vectors: Vectors) -> None:
        self._memory = memory
        self._vectors = vectors
        self.fired = 0
        self.searched = 0
        self.last_ms: float | None = None

    async def search(
        self,
        persona_id: str,
        message: str,
        *,
        exclude: set[str],
        turn: int,
        now: datetime,
    ) -> LateRecall | None:
        started = time.monotonic()
        try:
            await self._vectors.index(persona_id)
            query = await self._vectors.query_vector(message)
            nearest = await self._vectors.nearest(persona_id, query, limit=2)
        finally:
            self.searched += 1
            self.last_ms = (time.monotonic() - started) * 1000
        if not nearest:
            return None
        (note_id, best), runner_up = nearest[0], nearest[1][1] if len(nearest) > 1 else None
        if not rule_for(self._vectors.embedder.name).fires(best, runner_up):
            return None
        ref = f"note:{note_id}"
        if ref in exclude:
            return None  # already on the board this turn
        note = next(
            (n for n in await self._memory.notes(persona_id, limit=1, before_id=note_id + 1)),
            None,
        )
        if note is None or note.id != note_id:
            return None
        self.fired += 1
        vivid = note.vividness(now)
        text = note.gist if vivid != "vivid" or not note.detail else f"{note.gist} ({note.detail})"
        return LateRecall(
            item=BoardItem(
                text=text,
                vividness=vivid,
                ref=ref,
                names=[n.casefold() for n in note.names if n],
                keys=[w for w in terms(note.gist) if len(w) >= 5][:5],
            ),
            turn=turn,
            cue=frozenset(terms(message)),
        )


_GOODBYE = frozenset(
    "gn night goodnight bye byee ttyl cya later tc sleep sleeping baad milte".split()
)


def still_fits(
    late: LateRecall,
    message: str,
    *,
    turn: int,
    last_used_turn: int | None,
    delicate: bool,
) -> bool:
    """Whether a held memory can still come up on this turn. "haha yeah" is the perfect
    moment for "oh wait…"; "ok gn" is not."""
    said = set(re.findall(r"[\w']+", message.casefold()))
    if late.turn != turn - 1 or delicate or said & _GOODBYE:
        return False
    if last_used_turn is not None and turn - last_used_turn < LATE_EVERY:
        return False
    words = set(terms(message))
    # A longer message about something else means the moment has passed. Short ones
    # ("haha yeah", "true") are the same breath of conversation.
    return len(words) < 4 or bool(words & late.cue)
