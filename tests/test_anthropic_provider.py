import json

import anthropic
import httpx2
import pytest

from chatty.providers.anthropic_provider import AnthropicProvider
from chatty.providers.base import ChatMessage, ProviderError, SpeakerRequest, WorkerRequest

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
    assert body["system"] == [
        {"type": "text", "text": "You are Mira.", "cache_control": {"type": "ephemeral"}}
    ]
    # The conversation is cached up to the current message; the per-turn context comes
    # after it, so it never invalidates the cached history.
    assert body["messages"][0]["content"] == [
        {"type": "text", "text": "hi", "cache_control": {"type": "ephemeral"}}
    ]
    assert body["messages"][-1] == {"role": "system", "content": "Right now it's Thursday."}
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


async def test_slow_context_gets_its_own_cache_breakpoint():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content)
        return httpx2.Response(
            200, text=reply_stream(["ok"]), headers={"content-type": "text/event-stream"}
        )

    request = SpeakerRequest(
        stable_system="sheet",
        slow_system="you've talked 14 times",
        volatile_system="now",
        messages=(
            ChatMessage("user", "hi"),
            ChatMessage("assistant", "hey"),
            ChatMessage("user", "sup"),
        ),
        max_tokens=100,
        effort="low",
    )
    [e async for e in provider_with(handler).stream(request)]
    body = captured["body"]
    assert [b["text"] for b in body["system"]] == ["sheet", "you've talked 14 times"]
    assert all(b["cache_control"] == {"type": "ephemeral"} for b in body["system"])
    assert body["messages"][0] == {"role": "user", "content": "hi"}
    assert body["messages"][2]["content"][0]["cache_control"] == {"type": "ephemeral"}


async def test_models_without_system_messages_get_context_in_the_user_turn():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content)
        return httpx2.Response(
            200, text=reply_stream(["ok"]), headers={"content-type": "text/event-stream"}
        )

    [e async for e in provider_with(handler, model="claude-sonnet-5").stream(REQUEST)]
    messages = captured["body"]["messages"]
    assert [m["role"] for m in messages] == ["user"]
    cached, context = messages[0]["content"]
    assert cached["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in context
    assert "Right now it's Thursday." in context["text"]


async def test_a_rejected_system_message_falls_back_to_the_user_turn():
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if any(m["role"] == "system" for m in body["messages"]):
            return httpx2.Response(
                400,
                json={
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "message": "role 'system' is not supported on this model",
                    },
                },
            )
        return httpx2.Response(
            200, text=reply_stream(["ok"]), headers={"content-type": "text/event-stream"}
        )

    provider = provider_with(handler, model="claude-haiku-5-5")
    events = [e async for e in provider.stream(REQUEST)]
    assert events[-1].kind == "done"
    events = [e async for e in provider.stream(REQUEST)]
    assert len(bodies) == 3  # one rejection, then the user-turn layout from then on


async def test_complete_json_requests_a_schema_and_returns_text():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content)
        return httpx2.Response(
            200,
            json={
                "id": "msg_2",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": '{"ok": true}'}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 50, "output_tokens": 5},
            },
        )

    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    result = await provider_with(handler, model="claude-haiku-5-5").complete_json(
        WorkerRequest(system="judge", prompt="grade this", schema=schema, max_tokens=500)
    )
    assert result.text == '{"ok": true}'
    assert result.usage[0].output_tokens == 5
    body = captured["body"]
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    assert body["output_config"]["effort"] == "low"
    assert "stream" not in body or body["stream"] is False


async def test_complete_json_refusal_raises():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "msg_3",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [],
                "stop_reason": "refusal",
                "stop_sequence": None,
                "usage": {"input_tokens": 50, "output_tokens": 0},
            },
        )

    with pytest.raises(ProviderError) as err:
        await provider_with(handler, model="claude-haiku-5-5").complete_json(
            WorkerRequest(system="s", prompt="p", schema={"type": "object"})
        )
    assert err.value.code == "declined"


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
    from chatty.config import Settings
    from chatty.models import build_provider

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
