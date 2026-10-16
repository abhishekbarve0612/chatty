"""Provider-neutral speaker interface."""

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
    # Same for every turn with a given character, so providers can cache it.
    stable_system: str
    # Changes every turn: time, what's on the character's mind, rhythm hints.
    volatile_system: str
    messages: tuple[ChatMessage, ...]
    max_tokens: int
    effort: str


@dataclass(frozen=True)
class ProviderEvent:
    # "usage" reports tokens known so far (the prompt side arrives before any text), so a
    # reply that is stopped early can still be costed. "done"/"declined" carry the final
    # usage, one part per model call (more than one when a fallback model took over).
    kind: Literal["text", "usage", "done", "declined"]
    text: str = ""
    usage: tuple[UsagePart, ...] = ()


class ProviderError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class Provider(Protocol):
    name: str

    def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]: ...

    async def aclose(self) -> None: ...
