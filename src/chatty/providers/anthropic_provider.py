"""Claude speaker using the official Anthropic SDK.

History is sent as plain text turns and never carries thinking blocks. The app rebuilds
context every turn (trimming, volatile system text), and only a history without thinking
blocks may be edited freely between requests. A chat reply at low effort loses nothing
by not replaying earlier reasoning.
"""

from collections.abc import AsyncIterator

import anthropic

from chatty.pricing import UsagePart
from chatty.providers.base import ProviderError, ProviderEvent, SpeakerRequest

# Models that accept server-side refusal fallback with `fallbacks: "default"`.
_FALLBACK_MODELS = {
    "claude-fable-5-1",
    "claude-fable-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"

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

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        params = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": request.stable_system,
                    "cache_control": {"type": "ephemeral"},
                },
                {"type": "text", "text": request.volatile_system},
            ],
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "output_config": {"effort": request.effort},
        }
        if self._fallbacks:
            stream_cm = self._client.beta.messages.stream(
                **params, betas=[_FALLBACK_BETA], fallbacks="default"
            )
        else:
            stream_cm = self._client.messages.stream(**params)

        try:
            async with stream_cm as stream:
                async for event in stream:
                    if event.type == "content_block_delta" and event.delta.type == "text_delta":
                        yield ProviderEvent("text", event.delta.text)
                    elif event.type == "message_start":
                        yield ProviderEvent(
                            "usage", usage=(_part(event.message.model, event.message.usage, None),)
                        )
                final = await stream.get_final_message()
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
            raise ProviderError(
                "provider_error",
                f"The model provider returned an error ({exc.status_code}).",
                retryable=exc.status_code >= 500,
            ) from exc

        usage = _final_usage(final)
        if final.stop_reason == "refusal":
            yield ProviderEvent("declined", usage=usage)
        else:
            yield ProviderEvent("done", usage=usage)

    async def aclose(self) -> None:
        await self._client.close()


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
