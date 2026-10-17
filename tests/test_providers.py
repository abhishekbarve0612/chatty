"""Phase G: OpenAI-compatible providers, free and unknown costs, the model picker,
batched consolidation."""

import dataclasses
import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from chatty.app import attach_memory, create_app
from chatty.config import Settings
from chatty.conversation import Conversation
from chatty.errors import TurnRejected
from chatty.jobs import JobRunner
from chatty.models import Router, build_provider
from chatty.pricing import UsagePart, price
from chatty.providers.base import (
    ChatMessage,
    ProviderError,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)
from chatty.providers.catalog import ModelSpec, is_free, parse
from chatty.providers.fake import FakeProvider
from chatty.providers.openai_compat import OpenAICompatProvider, extract_json
from chatty.store import CallFilter, Store
from helpers import PricedFake, collect
from test_memory import INTERVIEW, Clock, P, consolidated

REQUEST = SpeakerRequest(
    stable_system="You are Frieren.",
    slow_system="You two have talked 3 times.",
    volatile_system="Right now it's Monday.",
    messages=(
        ChatMessage("user", "hi"),
        ChatMessage("assistant", "hey"),
        ChatMessage("user", "yo"),
    ),
    max_tokens=256,
    effort="low",
)
WORK = WorkerRequest(system="Summarize.", prompt="text", schema={"type": "object"})


def sse(*chunks: dict, done: bool = True) -> str:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    return "".join(lines) + ("data: [DONE]\n\n" if done else "")


def compat(handler, spec="ollama:qwen3:8b", free=True) -> OpenAICompatProvider:
    client = httpx2.AsyncClient(base_url="http://test/v1/", transport=httpx2.MockTransport(handler))
    return OpenAICompatProvider(parse(spec), base_url="http://test/v1", free=free, client=client)


# catalog and prices


def test_model_specs_name_their_provider():
    assert parse("claude-haiku-5-5") == ModelSpec("anthropic", "claude-haiku-5-5")
    assert parse("anthropic:claude-haiku-5-5").id == "claude-haiku-5-5"
    assert parse("ollama:qwen3:8b") == ModelSpec("ollama", "qwen3:8b")
    assert parse("ollama:qwen3:8b").id == "ollama:qwen3:8b"
    assert parse("openrouter:meta-llama/llama-3.3-70b-instruct:free").provider == "openrouter"
    for bad in ("", "  ", "ollama:", "mistral:large"):
        with pytest.raises(ValueError):
            parse(bad)
    assert is_free(parse("ollama:llama3.2"))
    assert is_free(parse("openrouter:deepseek/deepseek-r1:free"))
    assert not is_free(parse("openrouter:openai/gpt-5"))
    assert is_free(parse("groq:llama-3.3-70b-versatile"), frozenset({"groq"}))
    assert not is_free(parse("groq:llama-3.3-70b-versatile"))


def test_free_unknown_and_batched_costs():
    free = price((UsagePart("ollama:qwen3:8b", input_tokens=900, output_tokens=40, free=True),))
    assert (free.status, free.usd, free.input_tokens) == ("free", 0.0, 900)
    silent = price((UsagePart("groq:llama", reported=False),))
    assert (silent.status, silent.usd) == ("unknown", None)  # never $0
    free_silent = price((UsagePart("ollama:x", reported=False, free=True),))
    assert free_silent.status == "free"
    unpriced = price((UsagePart("groq:llama", input_tokens=10, output_tokens=1),))
    assert (unpriced.status, unpriced.usd) == ("unpriced", None)

    part = UsagePart("claude-haiku-5-5", input_tokens=1_000_000, output_tokens=1_000_000)
    full = price((part,))
    half = price((dataclasses.replace(part, batch=True),))
    assert half.usd == pytest.approx(full.usd / 2)


# the OpenAI-compatible adapter


async def test_compat_streams_text_drops_thinking_and_maps_usage():
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        body = sse(
            {"choices": [{"delta": {"content": "<thi"}}]},
            {"choices": [{"delta": {"content": "nk>planning</think>hey "}}]},
            {"choices": [{"delta": {"content": "there"}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 7,
                    "prompt_tokens_details": {"cached_tokens": 100},
                },
            },
        )
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    events = [e async for e in compat(handler).stream(REQUEST)]
    assert "".join(e.text for e in events if e.kind == "text") == "hey there"
    assert events[0].kind == "usage" and not events[0].usage[0].reported
    done = events[-1]
    assert done.kind == "done"
    assert done.usage[0] == UsagePart(
        "ollama:qwen3:8b", input_tokens=20, cache_read_tokens=100, output_tokens=7, free=True
    )
    body = seen[0]
    assert body["model"] == "qwen3:8b" and body["stream"] is True
    assert body["messages"][0] == {
        "role": "system",
        "content": "You are Frieren.\n\nYou two have talked 3 times.",
    }
    # The volatile context rides at the end of the current message, after the history.
    assert body["messages"][-1]["role"] == "user"
    assert body["messages"][-1]["content"].endswith("<context>\nRight now it's Monday.\n</context>")
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]


async def test_compat_reply_without_usage_costs_unknown():
    def handler(request):
        return httpx2.Response(200, text=sse({"choices": [{"delta": {"content": "hi"}}]}))

    events = [e async for e in compat(handler, "groq:llama", free=False).stream(REQUEST)]
    assert price(events[-1].usage).status == "unknown"


async def test_compat_json_steps_down_to_a_mode_the_provider_accepts():
    modes = []

    def handler(request):
        body = json.loads(request.content)
        fmt = (body.get("response_format") or {}).get("type", "prompt")
        modes.append(fmt)
        if fmt == "json_schema":
            return httpx2.Response(400, json={"error": "response_format json_schema unsupported"})
        reply = '```json\n{"ok": true}\n```'
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            },
        )

    provider = compat(handler)
    result = await provider.complete_json(WORK)
    assert result.text == '{"ok": true}'
    await provider.complete_json(WORK)
    assert modes == ["json_schema", "json_object", "json_object"]  # remembered


def test_json_is_found_inside_thinking_and_fences():
    assert extract_json('<think>{"no": 1}</think>\n{"yes": 2}') == '{"yes": 2}'
    assert extract_json('Sure! ```json\n{"a": [1]}\n``` hope that helps') == '{"a": [1]}'


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "provider_auth", False),
        (404, "model_not_found", False),
        (429, "rate_limited", True),
        (503, "provider_error", True),
        (400, "provider_error", False),
    ],
)
async def test_compat_errors_are_mapped(status, code, retryable):
    provider = compat(lambda r: httpx2.Response(status, json={"error": "secret detail"}))
    with pytest.raises(ProviderError) as err:
        [e async for e in provider.stream(REQUEST)]
    assert (err.value.code, err.value.retryable) == (code, retryable)
    assert "secret" not in err.value.message


async def test_an_unreachable_local_model_says_so():
    def handler(request):
        raise httpx2.ConnectError("refused")

    with pytest.raises(ProviderError) as err:
        await compat(handler).complete_json(WORK)
    assert err.value.code == "provider_unreachable" and "Ollama" in err.value.message


def test_build_provider_routes_by_spec(tmp_path):
    settings = Settings(
        provider="live",
        groq_api_key="gk",
        free_tier="groq",
        ollama_base_url="http://box:11434/v1",
        data_dir=tmp_path,
        _env_file=None,
    )
    groq = build_provider(settings, spec="groq:llama-3.3-70b-versatile")
    assert (groq.name, groq.model, groq._free) == ("groq", "groq:llama-3.3-70b-versatile", True)
    assert groq._client.headers["authorization"] == "Bearer gk"
    local = build_provider(settings, spec="ollama:qwen3:8b")
    assert str(local._client.base_url) == "http://box:11434/v1/"
    assert "authorization" not in local._client.headers
    assert build_provider(settings, spec="claude-haiku-5-5").name == "anthropic"


# the model picker


async def test_a_picked_model_applies_from_the_next_call(settings):
    store = Store(settings.db_path)
    made: dict[str, FakeProvider] = {}

    def factory(spec):
        made[spec] = FakeProvider(chunk_delay=0)
        made[spec].model = spec
        return made[spec]

    router = Router(
        settings.model_copy(update={"model": "claude-haiku-5-5"}), store=store, factory=factory
    )
    speaker = router.roles.speaker
    assert speaker.model == "claude-haiku-5-5"
    await router.choose("speaker", "ollama:qwen3:8b")
    assert speaker.model == "ollama:qwen3:8b"
    assert router.roles.careful.model == "ollama:qwen3:8b"  # follows the speaker
    assert router.roles.memory.model == "ollama:qwen3:8b"
    await router.choose("memory", "anthropic:claude-sonnet-5-5")
    assert router.roles.memory.model == "claude-sonnet-5-5"

    again = Router(settings, store=store, factory=factory)
    await again.load()  # survives a restart
    assert again.spec("speaker") == "ollama:qwen3:8b"
    await again.choose("speaker", None)
    assert again.spec("speaker") == settings.model
    with pytest.raises(TurnRejected):
        await again.choose("judge", "claude-haiku-5-5")
    with pytest.raises(TurnRejected):
        await again.choose("speaker", "nope:model")
    store.close()


def test_a_provider_without_a_key_cannot_be_picked(tmp_path):
    live = Settings(provider="live", data_dir=tmp_path, _env_file=None)
    router = Router(live, factory=lambda spec: FakeProvider())
    catalog = router.catalog()
    groq = next(p for p in catalog["providers"] if p["id"] == "groq")
    assert groq["configured"] is False
    import asyncio

    with pytest.raises(TurnRejected) as err:
        asyncio.run(router.choose("speaker", "groq:llama-3.3-70b-versatile"))
    assert err.value.code == "provider_not_configured"
    asyncio.run(router.choose("speaker", "ollama:qwen3:8b"))  # local: no key needed


def test_models_endpoint_and_picking_over_http(settings):
    with TestClient(create_app(settings, provider=FakeProvider(chunk_delay=0))) as client:
        catalog = client.get("/api/models").json()
        assert catalog["demo"] is True
        assert catalog["roles"]["speaker"] == {
            "model": settings.model,
            "picked": False,
            "pickable": True,
        }
        haiku = next(m for m in catalog["models"] if m["id"] == "claude-haiku-5-5")
        assert haiku["capabilities"] == {
            "streaming": True,
            "json": "schema",
            "batch": True,
            "caching": True,
        }
        assert haiku["priced"] and not haiku["free"]

        client.patch("/api/settings", json={"speaker_model": "ollama:qwen3:8b"})
        roles = client.get("/api/models").json()["roles"]
        assert roles["speaker"] == {"model": "ollama:qwen3:8b", "picked": True, "pickable": True}
        local = next(m for m in client.get("/api/models").json()["models"] if m["in_use"])
        assert local["free"] and local["in_use"] == ["speaker", "memory", "judge", "careful"]
        bad = client.patch("/api/settings", json={"memory_model": "mistral:large"})
        assert bad.status_code == 422
        client.patch("/api/settings", json={"speaker_model": None})
        assert client.get("/api/models").json()["roles"]["speaker"]["picked"] is False
        assert client.get("/api/state").json()["cost_display"] == "total"


# batched consolidation


class BatchFake(FakeProvider):
    """A memory model with a batch API that finishes when the test says so."""

    supports_batch = True
    model = "claude-haiku-5-5"

    def __init__(self, json_replies, fail=False):
        super().__init__(json_replies=json_replies, chunk_delay=0)
        self.submitted: list[tuple[WorkerRequest, str]] = []
        self.ready = False
        self.fail = fail

    async def submit_json(self, request, custom_id):
        self.submitted.append((request, custom_id))
        return f"batch_{len(self.submitted)}"

    async def collect_json(self, batch_id):
        if self.fail:
            raise ProviderError("batch_expired", "expired", retryable=True)
        if not self.ready:
            return None
        text = self._json_replies.pop(0)
        usage = UsagePart("claude-haiku-5-5", input_tokens=2000, output_tokens=200, batch=True)
        return WorkerResult(text=text, usage=(usage,))


@pytest.fixture
def batched(settings):
    stores = []

    def make(memory_json, **kw):
        clock = Clock()
        store = Store(settings.db_path)
        stores.append(store)
        jobs = JobRunner(store, clock=clock)
        # A priced speaker, so costs aren't demo costs.
        conv = Conversation(settings, store, PricedFake(chunk_delay=0), clock=clock, jobs=jobs)
        memory = BatchFake(memory_json, **kw)
        on = settings.model_copy(update={"memory_batch": True})
        attach_memory(jobs, store, conv, memory, on, clock=clock)
        return clock, store, jobs, conv, memory

    yield make
    for store in stores:
        store.close()


async def test_consolidation_can_run_as_a_batch(batched):
    clock, store, jobs, conv, memory = batched([INTERVIEW])
    for m in ("so my interview at razorpay is on thursday", "my sister priya says relax"):
        await collect(await conv.start_turn(m))
        clock.advance(minutes=1)
    clock.advance(minutes=31)
    await conv.sweep()
    await jobs.run_due()

    session = await store.latest_ended_session(P)
    job = await store.get_job(f"consolidation:{session.id}")
    assert (job.status, job.external_id) == ("submitted", "batch_1")
    assert memory.submitted[0][1] == f"consolidation-{session.id}"
    assert "razorpay" not in job.payload  # revisions only, never the conversation
    assert (await conv.snapshot())["memory"]["pending"] is True

    clock.advance(minutes=3)
    await jobs.run_due()
    assert (await store.get_job(job.key)).status == "submitted"  # still running

    memory.ready = True
    clock.advance(minutes=3)
    await jobs.run_due()
    assert (await store.get_job(job.key)).status == "done"
    assert [n.gist for n in await conv.memory.notes(P)] == [
        "Has a backend interview at Razorpay on Thursday"
    ]
    assert memory.worker_requests == []  # no direct call
    calls = await store.list_calls(CallFilter(kind="consolidation"), limit=5)
    assert len(calls) == 1 and calls[0]["usd"] == pytest.approx(
        0.5 * (2000 * 0.10 + 200 * 0.50) / 1e6
    )


async def test_a_batched_result_obeys_the_revisions_it_was_shown(batched):
    update = consolidated(notes=[{"op": "update", "id": 1, "gist": "Interview went great"}])
    clock, store, jobs, conv, memory = batched([INTERVIEW, update])
    memory.ready = True
    await collect(await conv.start_turn("so my interview at razorpay is on thursday ok"))
    clock.advance(minutes=31)
    await conv.sweep()
    await jobs.run_due()  # submit
    clock.advance(minutes=3)
    await jobs.run_due()  # collect and apply
    assert len(await conv.memory.notes(P)) == 1

    memory.ready = False
    await collect(await conv.start_turn("the razorpay interview went great"))
    clock.advance(minutes=31)
    await conv.sweep()
    await jobs.run_due()  # submitted, having seen note 1 at revision 1
    await conv.controls.edit_note(1, revision=1, gist="Interview at Razorpay, my words")
    memory.ready = True
    clock.advance(minutes=3)
    await jobs.run_due()
    assert [n.gist for n in await conv.memory.notes(P)] == ["Interview at Razorpay, my words"]


async def test_a_failed_batch_falls_back_to_a_direct_call(batched):
    clock, store, jobs, conv, memory = batched([INTERVIEW], fail=True)
    await collect(await conv.start_turn("so my interview at razorpay is on thursday ok"))
    clock.advance(minutes=31)
    await conv.sweep()
    await jobs.run_due()
    clock.advance(minutes=3)
    await jobs.run_due()
    assert len(memory.worker_requests) == 1
    assert len(await conv.memory.notes(P)) == 1
