"""Provider-neutral speaker interface."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol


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
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None


@dataclass(frozen=True)
class ProviderEvent:
    kind: Literal["text", "done", "declined"]
    text: str = ""
    usage: Usage = field(default_factory=Usage)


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
