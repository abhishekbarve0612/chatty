"""One adapter for OpenAI-compatible chat APIs: Ollama, OpenRouter, Groq, Gemini, OpenAI.

Prompt layout: the stable sheet and the slow context form one system message, then the
history; the volatile context rides at the end of the current user message, so the
prefix stays the same between turns for providers that cache prompts automatically.

Structured output tries the provider's JSON-schema mode first, then plain JSON mode,
then the schema spelled out in the prompt, and remembers the first one that works. The
app validates every result either way (structured.py).

Usage: when a provider sends none, the call is recorded as unknown, never as $0. A free
model (local, or a free tier) is recorded as free.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx2

from chatty.pricing import UsagePart
from chatty.providers.base import (
    ProviderError,
    ProviderEvent,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)
from chatty.providers.catalog import PROVIDERS, JsonMode, ModelSpec

_JSON_MODES: tuple[JsonMode, ...] = ("schema", "object", "prompt")
_THINK_OPEN, _THINK_CLOSE = "<think>", "</think>"


class OpenAICompatProvider:
    supports_batch = False

    def __init__(
        self,
        spec: ModelSpec,
        *,
        base_url: str,
        api_key: str | None = None,
        free: bool = False,
        client: httpx2.AsyncClient | None = None,
    ) -> None:
        info = PROVIDERS[spec.provider]
        self.name = spec.provider
        self.model = spec.id
        self._model = spec.model
        self._label = info.name
        self._free = free
        self._json_mode: JsonMode = info.json
        # OpenAI's newer models only accept max_completion_tokens.
        self._max_key = "max_completion_tokens" if spec.provider == "openai" else "max_tokens"
        headers = {"X-Title": "Chatty"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = client or httpx2.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=httpx2.Timeout(60.0, connect=5.0),
        )

    # speaker

    def _messages(self, request: SpeakerRequest) -> list[dict[str, str]]:
        system = request.stable_system
        if request.slow_system:
            system = f"{system}\n\n{request.slow_system}"
        messages = [{"role": "system", "content": system}]
        messages += [{"role": m.role, "content": m.content} for m in request.messages]
        if request.volatile_system:
            context = f"<context>\n{request.volatile_system}\n</context>"
            if messages[-1]["role"] == "user":
                messages[-1] = {
                    "role": "user",
                    "content": f"{messages[-1]['content']}\n\n{context}",
                }
            else:
                messages.append({"role": "user", "content": context})
        return messages

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        body = {
            "model": self._model,
            "messages": self._messages(request),
            self._max_key: request.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # Nothing is known about the cost until the end: a reply stopped early is unknown
        # (or free), never $0.
        yield ProviderEvent("usage", usage=(self._unreported(),))
        usage: dict | None = None
        finish: str | None = None
        think = _ThinkFilter()
        with self._mapped_errors():
            async with self._client.stream("POST", "chat/completions", json=body) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise self._status_error(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if chunk.get("error"):
                        raise ProviderError(
                            "provider_error",
                            f"{self._label} returned an error mid-reply.",
                            retryable=True,
                        )
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        text = (choice.get("delta") or {}).get("content")
                        if text and (shown := think.feed(text)):
                            yield ProviderEvent("text", shown)
                        finish = choice.get("finish_reason") or finish
        if rest := think.close():
            yield ProviderEvent("text", rest)
        parts = (self._part(usage),)
        yield ProviderEvent("declined" if finish == "content_filter" else "done", usage=parts)

    # structured calls

    async def complete_json(self, request: WorkerRequest) -> WorkerResult:
        start = _JSON_MODES.index(self._json_mode)
        for mode in _JSON_MODES[start:]:
            response = await self._post_json(request, mode)
            if response.status_code == 400 and mode != "prompt" and _rejects_format(response):
                self._json_mode = _JSON_MODES[_JSON_MODES.index(mode) + 1]
                continue
            if response.status_code >= 400:
                raise self._status_error(response)
            data = response.json()
            choice = (data.get("choices") or [{}])[0]
            usage = (self._part(data.get("usage")),)
            if choice.get("finish_reason") == "content_filter":
                raise ProviderError("declined", "The model declined this task.", retryable=False)
            if choice.get("finish_reason") == "length":
                raise ProviderError("truncated", "The result was cut off.", retryable=True)
            text = (choice.get("message") or {}).get("content") or ""
            return WorkerResult(text=extract_json(text), usage=usage)
        raise ProviderError("provider_error", "No JSON mode worked.", retryable=False)

    async def _post_json(self, request: WorkerRequest, mode: JsonMode) -> httpx2.Response:
        system = request.system
        if mode != "schema":
            system += (
                "\n\nReply with only a JSON object that matches this JSON schema, and "
                f"nothing else:\n{json.dumps(request.schema)}"
            )
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": request.prompt},
            ],
            self._max_key: request.max_tokens,
        }
        if mode == "schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "schema": request.schema, "strict": False},
            }
        elif mode == "object":
            body["response_format"] = {"type": "json_object"}
        with self._mapped_errors():
            return await self._client.post("chat/completions", json=body)

    async def aclose(self) -> None:
        await self._client.aclose()

    # helpers

    def _unreported(self) -> UsagePart:
        return UsagePart(self.model, free=self._free, reported=False)

    def _part(self, usage: dict | None) -> UsagePart:
        if not usage:
            return self._unreported()
        prompt = usage.get("prompt_tokens") or 0
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        return UsagePart(
            self.model,
            input_tokens=max(prompt - cached, 0),
            cache_read_tokens=cached,
            output_tokens=usage.get("completion_tokens"),
            free=self._free,
        )

    def _status_error(self, response: httpx2.Response) -> ProviderError:
        code = response.status_code
        if code in (401, 403):
            return ProviderError(
                "provider_auth", f"{self._label} rejected the credentials.", retryable=False
            )
        if code == 404:
            return ProviderError(
                "model_not_found",
                f"{self._label} doesn't know the model {self._model!r}.",
                retryable=False,
            )
        if code == 429:
            return ProviderError(
                "rate_limited", f"{self._label} is busy. Try again shortly.", retryable=True
            )
        return ProviderError(
            "provider_error",
            f"{self._label} returned an error ({code}).",
            retryable=code >= 500,
        )

    def _mapped_errors(self):
        return _MappedErrors(self._label)


class _MappedErrors:
    """Network failures become ProviderErrors that are safe to show and log."""

    def __init__(self, label: str) -> None:
        self._label = label

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind, exc, tb) -> bool:
        if isinstance(exc, httpx2.TimeoutException | httpx2.TransportError):
            raise ProviderError(
                "provider_unreachable", f"Couldn't reach {self._label}.", retryable=True
            ) from exc
        if isinstance(exc, json.JSONDecodeError):
            raise ProviderError(
                "provider_error", f"{self._label} sent an unreadable reply.", retryable=True
            ) from exc
        return False


def _rejects_format(response: httpx2.Response) -> bool:
    """A 400 that is about the JSON mode, not the request as a whole."""
    text = response.text.casefold()
    return any(w in text for w in ("response_format", "json", "schema", "not supported"))


def extract_json(text: str) -> str:
    """The JSON object in a reply that may wrap it in thinking or a code fence."""
    if _THINK_CLOSE in text:
        text = text.rsplit(_THINK_CLOSE, 1)[1]
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text.strip()


class _ThinkFilter:
    """Drops <think>…</think> reasoning that some local models put in their replies."""

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False

    def feed(self, text: str) -> str:
        self._buf += text
        out: list[str] = []
        while True:
            if self._inside:
                end = self._buf.find(_THINK_CLOSE)
                if end < 0:
                    self._buf = self._buf[-(len(_THINK_CLOSE) - 1) :]
                    return "".join(out)
                self._buf = self._buf[end + len(_THINK_CLOSE) :].lstrip()
                self._inside = False
            else:
                start = self._buf.find(_THINK_OPEN)
                if start < 0:
                    keep = _partial_suffix(self._buf, _THINK_OPEN)
                    out.append(self._buf[: len(self._buf) - keep])
                    self._buf = self._buf[len(self._buf) - keep :]
                    return "".join(out)
                out.append(self._buf[:start])
                self._buf = self._buf[start + len(_THINK_OPEN) :]
                self._inside = True

    def close(self) -> str:
        rest = "" if self._inside else self._buf
        self._buf, self._inside = "", False
        return rest


def _partial_suffix(text: str, tag: str) -> int:
    """How many trailing characters of text could be the start of tag."""
    for n in range(min(len(tag) - 1, len(text)), 0, -1):
        if tag.startswith(text[-n:]):
            return n
    return 0
