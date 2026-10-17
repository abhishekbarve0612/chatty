"""Claude speaker using the official Anthropic SDK.

History is sent as plain text turns and never carries thinking blocks. The app rebuilds
context every turn (trimming, volatile system text), and only a history without thinking
blocks may be edited freely between requests. A chat reply at low effort loses nothing
by not replaying earlier reasoning.

Prompt layout, for caching (the prefix must stay byte-identical between turns):

    system:   stable sheet [cache] · slow canon/relationship [cache]
    messages: history ... current user message [cache]
              then the volatile context, after the last breakpoint

The volatile context goes in a mid-conversation system message where the model supports
one. Elsewhere it rides as a second text block in the current user message, which still
sits after the breakpoint.
"""

import contextlib
import dataclasses
from collections.abc import AsyncIterator, Iterator

import anthropic

from chatty.pricing import UsagePart
from chatty.providers.base import (
    ProviderError,
    ProviderEvent,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)

# Models that accept server-side refusal fallback with `fallbacks: "default"`.
_FALLBACK_MODELS = {
    "claude-fable-5-1",
    "claude-fable-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Models that accept {"role": "system"} inside messages. If one rejects it anyway, the
# provider switches to the user-turn layout for the rest of its life.
_SYSTEM_ROLE_MODELS = {
    "claude-fable-5-1",
    "claude-fable-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
}

_CACHE = {"type": "ephemeral"}


class AnthropicProvider:
    name = "anthropic"
    # Worker calls can go through the Message Batches API (half price, slower).
    supports_batch = True

    def __init__(
        self,
        model: str,
        *,
        fallbacks: bool = True,
        api_key: str | None = None,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        # Without an explicit key the SDK resolves credentials itself (ANTHROPIC_API_KEY in
        # the process environment, or an `ant auth login` profile).
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=anthropic.Timeout(60.0, connect=5.0), max_retries=1
        )
        self.model = model
        self._fallbacks = fallbacks and model in _FALLBACK_MODELS
        self._system_role = model in _SYSTEM_ROLE_MODELS

    def _speaker_params(self, request: SpeakerRequest) -> dict:
        system = [{"type": "text", "text": request.stable_system, "cache_control": _CACHE}]
        if request.slow_system:
            system.append({"type": "text", "text": request.slow_system, "cache_control": _CACHE})

        messages: list[dict] = [{"role": m.role, "content": m.content} for m in request.messages]
        if messages:
            last = messages[-1]
            blocks = [{"type": "text", "text": last["content"], "cache_control": _CACHE}]
            if request.volatile_system and not self._system_role:
                blocks.append(
                    {"type": "text", "text": f"<context>\n{request.volatile_system}\n</context>"}
                )
            last["content"] = blocks
        if request.volatile_system and self._system_role:
            messages.append({"role": "system", "content": request.volatile_system})

        return {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": system,
            "messages": messages,
            "output_config": {"effort": request.effort},
        }

    def _open(self, params: dict):
        if self._fallbacks:
            return self._client.beta.messages.stream(
                **params, betas=[_FALLBACK_BETA], fallbacks="default"
            )
        return self._client.messages.stream(**params)

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        try:
            async for event in self._stream(request):
                yield event
        except anthropic.BadRequestError as exc:
            # Rejected before any output, so trying again with the other layout is safe.
            if not (self._system_role and _rejects_system_role(exc)):
                raise _provider_error(exc) from exc
            self._system_role = False
            async for event in self._stream(request):
                yield event

    async def _stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        with _mapped_errors(passthrough=(anthropic.BadRequestError,)):
            async with self._open(self._speaker_params(request)) as stream:
                async for event in stream:
                    if event.type == "content_block_delta" and event.delta.type == "text_delta":
                        yield ProviderEvent("text", event.delta.text)
                    elif event.type == "message_start":
                        yield ProviderEvent(
                            "usage", usage=(_part(event.message.model, event.message.usage, None),)
                        )
                final = await stream.get_final_message()

        usage = _final_usage(final)
        if final.stop_reason == "refusal":
            yield ProviderEvent("declined", usage=usage)
        else:
            yield ProviderEvent("done", usage=usage)

    def _json_params(self, request: WorkerRequest) -> dict:
        return {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": [{"type": "text", "text": request.system}],
            "messages": [{"role": "user", "content": request.prompt}],
            "output_config": {
                "effort": request.effort,
                "format": {"type": "json_schema", "schema": request.schema},
            },
        }

    async def complete_json(self, request: WorkerRequest) -> WorkerResult:
        params = self._json_params(request)
        with _mapped_errors():
            if self._fallbacks:
                final = await self._client.beta.messages.create(
                    **params, betas=[_FALLBACK_BETA], fallbacks="default"
                )
            else:
                final = await self._client.messages.create(**params)
        return _json_result(final)

    async def submit_json(self, request: WorkerRequest, custom_id: str) -> str:
        """Queue one structured call as a Message Batch. Returns the batch id."""
        with _mapped_errors():
            batch = await self._client.messages.batches.create(
                requests=[{"custom_id": custom_id, "params": self._json_params(request)}]
            )
        return batch.id

    async def collect_json(self, batch_id: str) -> WorkerResult | None:
        """The batch's result, or None while it is still running. A batch that errored,
        expired or was canceled raises a ProviderError."""
        with _mapped_errors():
            batch = await self._client.messages.batches.retrieve(batch_id)
            if batch.processing_status != "ended":
                return None
            async for entry in await self._client.messages.batches.results(batch_id):
                if entry.result.type != "succeeded":
                    raise ProviderError(
                        f"batch_{entry.result.type}",
                        f"The batched call {entry.result.type}.",
                        retryable=True,
                    )
                result = _json_result(entry.result.message)
                usage = tuple(dataclasses.replace(u, batch=True) for u in result.usage)
                return WorkerResult(text=result.text, usage=usage)
        raise ProviderError("batch_empty", "The batch had no result.", retryable=True)

    async def aclose(self) -> None:
        await self._client.close()


def _json_result(final) -> WorkerResult:
    usage = _final_usage(final)
    if final.stop_reason == "refusal":
        raise ProviderError("declined", "The model declined this task.", retryable=False)
    text = "".join(b.text for b in final.content if b.type == "text")
    if final.stop_reason == "max_tokens":
        raise ProviderError("truncated", "The result was cut off.", retryable=True)
    return WorkerResult(text=text, usage=usage)


def _rejects_system_role(exc: anthropic.BadRequestError) -> bool:
    return "role" in str(exc) and "system" in str(exc)


def _provider_error(exc: anthropic.APIStatusError) -> ProviderError:
    return ProviderError(
        "provider_error",
        f"The model provider returned an error ({exc.status_code}).",
        retryable=exc.status_code >= 500,
    )


@contextlib.contextmanager
def _mapped_errors(passthrough: tuple[type[Exception], ...] = ()) -> Iterator[None]:
    """Turn SDK exceptions into ProviderErrors that are safe to show and log."""
    try:
        yield
    except passthrough:
        raise
    except TypeError as exc:
        # The SDK raises TypeError before sending when no credentials resolve at all.
        if "authentication" not in str(exc):
            raise
        raise ProviderError(
            "provider_auth",
            "No Anthropic API key found. Set ANTHROPIC_API_KEY in .env or the environment.",
            retryable=False,
        ) from exc
    except anthropic.AuthenticationError as exc:
        raise ProviderError(
            "provider_auth", "The model provider rejected the credentials.", retryable=False
        ) from exc
    except anthropic.RateLimitError as exc:
        raise ProviderError(
            "rate_limited", "The model provider is busy. Try again shortly.", retryable=True
        ) from exc
    except (anthropic.APIConnectionError, anthropic.APITimeoutError) as exc:
        raise ProviderError(
            "provider_unreachable", "Couldn't reach the model provider.", retryable=True
        ) from exc
    except anthropic.APIStatusError as exc:
        raise _provider_error(exc) from exc


def _part(model: str, usage, output_tokens: int | None) -> UsagePart:
    return UsagePart(
        model=str(model),
        input_tokens=usage.input_tokens or 0,
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
        output_tokens=output_tokens,
    )


def _final_usage(final) -> tuple[UsagePart, ...]:
    """One part per model call. With a server-side fallback, each attempt is billed at its
    own model's rate and is listed separately in usage.iterations."""
    iterations = getattr(final.usage, "iterations", None) or []
    parts = tuple(
        _part(getattr(it, "model", None) or final.model, it, it.output_tokens)
        for it in iterations
        if it.type in ("message", "fallback_message")
    )
    return parts or (_part(final.model, final.usage, final.usage.output_tokens),)
