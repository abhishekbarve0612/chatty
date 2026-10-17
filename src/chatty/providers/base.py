"""Provider-neutral model interface.

Two kinds of call go through a provider: the speaker's streamed reply, and short
structured "worker" calls (consolidation, summaries, eval judging) that return JSON. Every
adapter (Anthropic today; OpenAI-compatible endpoints such as Ollama or OpenRouter later)
implements both, so a role can move to another model without touching the callers.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

from chatty.pricing import UsagePart


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class SpeakerRequest:
    """One reply's prompt, in the order a provider should lay it out for caching.

    stable_system, slow_system and messages form a prefix that only grows between turns;
    volatile_system changes every turn and belongs after the conversation, so it never
    invalidates the cached history.
    """

    # Same for every turn with a given character and language.
    stable_system: str
    # Changes every turn: time, what's on the character's mind, rhythm hints.
    volatile_system: str
    messages: tuple[ChatMessage, ...]
    max_tokens: int
    effort: str
    # Changes rarely (after a conversation is remembered): canon, relationship.
    slow_system: str = ""


@dataclass(frozen=True)
class ProviderEvent:
    # "usage" reports tokens known so far (the prompt side arrives before any text), so a
    # reply that is stopped early can still be costed. "done"/"declined" carry the final
    # usage, one part per model call (more than one when a fallback model took over).
    kind: Literal["text", "usage", "done", "declined"]
    text: str = ""
    usage: tuple[UsagePart, ...] = ()


@dataclass(frozen=True)
class WorkerRequest:
    """A one-shot structured call. The reply must be a JSON object matching `schema`."""

    system: str
    prompt: str
    schema: dict
    max_tokens: int = 4096
    effort: str = "low"


@dataclass(frozen=True)
class WorkerResult:
    text: str  # the raw JSON text; the caller validates it
    usage: tuple[UsagePart, ...] = ()


class ProviderError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class Provider(Protocol):
    name: str
    model: str

    def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]: ...

    async def complete_json(self, request: WorkerRequest) -> WorkerResult: ...

    async def aclose(self) -> None: ...
