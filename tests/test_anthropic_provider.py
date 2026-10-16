import json

import anthropic
import httpx2
import pytest

from chatty.providers.anthropic_provider import AnthropicProvider
from chatty.providers.base import ChatMessage, ProviderError, SpeakerRequest

REQUEST = SpeakerRequest(
    stable_system="You are Mira.",
    volatile_system="Right now it's Thursday.",
    messages=(ChatMessage("user", "hi"),),
    max_tokens=2048,
    effort="low",
)


def sse(*events: dict) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def reply_stream(text_parts: list[str], stop_reason: str = "end_turn") -> str:
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 1, "cache_read_input_tokens": 100},
    }
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        *[
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}}
            for t in text_parts
        ],
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 9},
        },
        {"type": "message_stop"},
    ]
    return sse(*events)


def provider_with(handler, model="claude-opus-5-5") -> AnthropicProvider:
    client = anthropic.AsyncAnthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider(model, client=client)


async def test_streams_text_and_sends_cacheable_system():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content)
        captured["beta"] = request.headers.get("anthropic-beta")
        body = reply_stream(["hey ", "you"])
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    provider = provider_with(handler)
    events = [e async for e in provider.stream(REQUEST)]

    assert "".join(e.text for e in events if e.kind == "text") == "hey you"
    assert events[-1].kind == "done"
    assert events[-1].usage[0].output_tokens == 9
    assert events[-1].usage[0].cache_read_tokens == 100
    assert [e.kind for e in events if e.kind == "usage"] == ["usage"]
    body = captured["body"]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in body["system"][1]
    assert body["output_config"] == {"effort": "low"}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in captured["beta"]
    assert "thinking" not in body


async def test_no_fallbacks_for_models_without_them():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content)
        body = reply_stream(["ok"])
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    provider = provider_with(handler, model="claude-haiku-5-5")
    [e async for e in provider.stream(REQUEST)]
    assert "fallbacks" not in captured["body"]


async def test_refusal_is_reported_as_declined():
    def handler(request: httpx2.Request) -> httpx2.Response:
        body = reply_stream([], stop_reason="refusal")
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    events = [e async for e in provider_with(handler).stream(REQUEST)]
    assert events[-1].kind == "declined"


async def test_auth_error_is_sanitized():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            401, json={"type": "error", "error": {"type": "authentication_error", "message": "bad"}}
        )

    with pytest.raises(ProviderError) as err:
        [e async for e in provider_with(handler).stream(REQUEST)]
    assert err.value.code == "provider_auth"
    assert "test" not in err.value.message


def test_api_key_in_dotenv_reaches_the_sdk(tmp_path, monkeypatch):
    from chatty.app import build_provider
    from chatty.config import Settings

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("CHATTY_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-from-dotenv\n")
    settings = Settings(_env_file=env)
    assert settings.anthropic_api_key.get_secret_value() == "sk-from-dotenv"
    assert "sk-from-dotenv" not in repr(settings)

    provider = build_provider(settings)
    assert provider._client.api_key == "sk-from-dotenv"


async def test_missing_credentials_give_a_clear_error(tmp_path, monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    with pytest.raises(ProviderError) as err:
        [e async for e in AnthropicProvider("claude-opus-5-5").stream(REQUEST)]
    assert err.value.code == "provider_auth"
    assert "ANTHROPIC_API_KEY" in err.value.message
