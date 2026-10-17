"""The "earlier today" fold: a long conversation's oldest part, kept as a short gist.

When a conversation outgrows the history budget, the messages that fall out of it are
folded, together with any earlier fold, into one paragraph. The speaker then sees that
paragraph plus the recent turns, the way a person remembers the start of a long talk
less exactly than the last few minutes. One small call per cut, in the background.
"""

import logging
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

from chatty.personas import PERSONAS
from chatty.providers.base import Provider
from chatty.spending import Spending
from chatty.store import JobRow, Store
from chatty.structured import call_structured

log = logging.getLogger(__name__)

_SOURCE_CHARS = 16_000


class Folded(BaseModel):
    summary: Annotated[str, AfterValidator(lambda t: t.strip()[:900])] = Field(
        description="At most 120 words"
    )


_SYSTEM = """You keep a running gist of the start of a long text conversation between a \
fictional character ("you") and a person ("them"). Merge the earlier gist (if any) with \
the newer messages into one paragraph of at most 120 words: what was talked about, what \
mattered to them, the mood, and anything left open. Plain past tense, no quotes, no \
invented details."""


class Folder:
    def __init__(
        self, store: Store, provider: Provider, spending: Spending, *, effort: str = "low"
    ) -> None:
        self._store = store
        self._provider = provider
        self._spending = spending
        self._effort = effort

    async def run(self, job: JobRow) -> None:
        """Job handler for kind 'gist_fold'. The key ends with the last message id to fold."""
        cut = int(job.key.rsplit(":", 1)[1])
        session = await self._store.get_session(job.session_id or "")
        if session is None or (session.fold_upto or 0) >= cut:
            return
        after = session.fold_upto or 0
        rows = [
            r for r in await self._store.messages(session.id) if after < r.id <= cut and r.content
        ]
        if not rows:
            return
        persona = PERSONAS.get(session.persona_id)
        lines = [
            f"{'them' if r.role == 'user' else 'you'}: {r.content.replace('<split>', ' / ')}"
            for r in rows
        ]
        newer = "\n".join(lines)[-_SOURCE_CHARS:]
        prompt = (
            f"You are {persona.name}.\n\n" if persona else ""
        ) + f"Earlier gist: {session.fold_text or '(none yet)'}\n\nNewer messages:\n{newer}"
        result = await call_structured(
            self._provider,
            self._spending,
            Folded,
            kind="gist_fold",
            system=_SYSTEM,
            prompt=prompt,
            max_tokens=1024,
            effort=self._effort,
            session_id=session.id,
            persona_id=session.persona_id,
        )
        if result.summary:
            await self._store.set_fold(session.id, result.summary, cut)
