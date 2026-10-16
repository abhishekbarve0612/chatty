import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from chatty.app import create_app
from chatty.conversation import Conversation, TurnRejected
from chatty.providers.fake import FakeProvider
from chatty.store import Store

T0 = datetime(2026, 10, 15, 18, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(settings):
    s = Store(settings.db_path)
    yield s
    s.close()


async def collect(turn):
    return [e async for e in turn.stream()]


async def test_reply_streams_thought_then_bubbles(settings, store, clock):
    provider = FakeProvider(["<pause>(oh no.)</pause>that's rough<split>you ok?"], chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    events = await collect(await conv.start_turn("my dog is sick"))

    kinds = [e["type"] for e in events]
    assert kinds[0] == "accepted" and kinds[-1] == "completed"
    assert kinds.index("thought_done") < kinds.index("bubble_start")
    assert kinds.count("bubble_start") == 2
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))

    snap = await conv.snapshot()
    user, reply = snap["messages"]
    assert reply["content"] == "that's rough<split>you ok?"
    assert reply["thought"] == "(oh no.)"


async def test_thoughts_never_go_back_to_the_model(settings, store, clock):
    provider = FakeProvider(["<pause>(hm)</pause>yeah", "sure"], chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    await collect(await conv.start_turn("is it weird to miss my old job"))
    await collect(await conv.start_turn("anyway"))
    sent = provider.requests[-1].messages
    assert [m.role for m in sent] == ["user", "assistant", "user"]
    assert sent[1].content == "yeah"


async def test_stop_keeps_only_what_was_said(settings, store, clock):
    provider = FakeProvider(
        ["first bubble here<split>second bubble never arrives"], chunk_delay=0.05
    )
    conv = Conversation(settings, store, provider, clock=clock)
    turn = await conv.start_turn("hello there friend")
    seen = []
    async for event in turn.stream():
        seen.append(event)
        if event["type"] == "text_delta":
            assert await conv.stop(turn.id)
    assert seen[-1]["type"] == "stopped"
    reply = (await conv.snapshot())["messages"][1]
    assert reply["interrupted"] is True
    assert "second" not in reply["content"]


async def test_new_message_interrupts_the_current_reply(settings, store, clock):
    provider = FakeProvider(["a long long long reply", "short"], chunk_delay=0.05)
    conv = Conversation(settings, store, provider, clock=clock)
    first = await conv.start_turn("tell me a story")
    first_events = asyncio.create_task(collect(first))
    await asyncio.sleep(0.08)
    second = await conv.start_turn("wait actually nevermind")
    assert (await first_events)[-1]["type"] == "stopped"
    assert (await collect(second))[-1]["type"] == "completed"


async def test_stale_stop_does_not_cancel_newer_turn(settings, store, clock):
    provider = FakeProvider(["one", "two"], chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    first = await conv.start_turn("hi")
    await collect(first)
    second = await conv.start_turn("hello again")
    assert await conv.stop(first.id) is False
    assert (await collect(second))[-1]["type"] == "completed"


async def test_quiet_gap_ends_conversation_and_light_chat_fades(settings, store, clock):
    provider = FakeProvider(["hey!", "oh nice", "welcome back"], chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    await collect(await conv.start_turn("hi"))
    await collect(await conv.start_turn("made pasta today"))

    clock.advance(minutes=45)
    await conv.sweep()
    assert (await conv.snapshot())["session_id"] is None

    # Within the light-chat window, the next conversation knows how the last one ended.
    clock.advance(hours=1)
    await collect(await conv.start_turn("back"))
    volatile = provider.requests[-1].volatile_system
    assert "How your last conversation ended" in volatile
    assert "made pasta today" in volatile
    assert "You last talked about 1 hour ago" in volatile

    # A light chat is forgotten verbatim after ~3 hours.
    clock.advance(minutes=45)
    await conv.sweep()
    clock.advance(hours=4)
    await conv.sweep()
    assert await store.latest_ended_session() is None
    assert (await conv.snapshot())["messages"] == []


async def test_conversation_survives_restart(settings, clock):
    first = Store(settings.db_path)
    conv = Conversation(settings, first, FakeProvider(["hey"], chunk_delay=0), clock=clock)
    await collect(await conv.start_turn("remember me?"))
    first.close()

    second = Store(settings.db_path)
    conv2 = Conversation(settings, second, FakeProvider(chunk_delay=0), clock=clock)
    assert [m["content"] for m in (await conv2.snapshot())["messages"]] == ["remember me?", "hey"]
    second.close()


async def test_rejects_empty_and_oversized_messages(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=clock)
    with pytest.raises(TurnRejected) as empty:
        await conv.start_turn("   ")
    assert empty.value.status == 422
    with pytest.raises(TurnRejected) as big:
        await conv.start_turn("x" * (settings.max_message_chars + 1))
    assert big.value.status == 413


async def test_http_stream_and_settings(settings):
    app = create_app(settings, provider=FakeProvider(["<react>👋</react>"], chunk_delay=0))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.patch("/api/settings", json={"persona_id": "jules"})
            assert r.json()["persona_id"] == "jules"
            r = await client.patch("/api/settings", json={"thoughts_display": "loud"})
            assert r.status_code == 422

            r = await client.post("/api/turns", json={"message": "ok gn"})
            assert r.headers["content-type"].startswith("text/event-stream")
            assert "event: reaction" in r.text and "event: completed" in r.text

            state = (await client.get("/api/state")).json()
            assert state["messages"][1]["content"] == "<react>👋</react>"


async def test_switching_persona_ends_session_and_does_not_share_previous_tail(
    settings, store, clock
):
    provider = FakeProvider(["Mira-only answer", "Jules-only answer"], chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    await collect(await conv.start_turn("private bakery discussion"))
    old_session = (await conv.snapshot())["session_id"]

    await conv.update_settings(persona_id="jules")
    switched = await conv.snapshot()
    assert switched["messages"] == []
    assert switched["session_id"] is None
    assert (await store.get_session(old_session)).ended_at is not None

    await collect(await conv.start_turn("hello Jules"))
    assert "private bakery discussion" not in provider.requests[-1].volatile_system
    assert "Mira-only answer" not in provider.requests[-1].volatile_system


async def test_same_persona_or_display_change_keeps_conversation(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(["hello"], chunk_delay=0), clock=clock)
    await collect(await conv.start_turn("hi"))
    old_session = (await conv.snapshot())["session_id"]
    await conv.update_settings(persona_id="mira", thoughts_display="hidden")
    snap = await conv.snapshot()
    assert snap["session_id"] == old_session
    assert len(snap["messages"]) == 2


async def test_invalid_settings_patch_makes_no_partial_change(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=clock)
    with pytest.raises(TurnRejected):
        await conv.update_settings(persona_id="jules", thoughts_display="invalid")
    assert (await conv.persona()).id == "mira"


async def test_state_exposes_configured_frontend_limits(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=clock)
    snap = await conv.snapshot()
    assert snap["max_message_chars"] == settings.max_message_chars
    assert snap["history"] == {
        "session_gap_minutes": settings.session_gap_minutes,
        "max_retention_hours": settings.max_retention_hours,
    }


class PricedFake(FakeProvider):
    """Fake replies that report Haiku-priced usage, as a real provider would."""

    name = "priced-fake"

    async def stream(self, request):
        from chatty.pricing import UsagePart
        from chatty.providers.base import ProviderEvent

        async for event in super().stream(request):
            if event.kind == "usage":
                yield ProviderEvent(
                    "usage", usage=(UsagePart("claude-haiku-5-5", input_tokens=2_000),)
                )
            elif event.kind == "done":
                yield ProviderEvent(
                    "done",
                    usage=(
                        UsagePart(
                            "claude-haiku-5-5",
                            input_tokens=2_000,
                            cache_read_tokens=1_000,
                            output_tokens=100,
                        ),
                    ),
                )
            else:
                yield event


async def test_every_reply_ends_with_a_receipt_and_running_totals(settings, store, clock):
    conv = Conversation(settings, store, PricedFake(["hey", "sure"], chunk_delay=0), clock=clock)
    first = (await collect(await conv.start_turn("hi")))[-1]
    second = (await collect(await conv.start_turn("again")))[-1]

    one_turn = 2_000 * 0.10 / 1e6 + 1_000 * 0.01 / 1e6 + 100 * 0.50 / 1e6
    assert first["cost"]["status"] == "exact"
    assert first["cost"]["usd"] == pytest.approx(one_turn)
    assert first["cost"]["input_tokens"] == 2_000 and first["cost"]["output_tokens"] == 100
    assert second["spending"]["conversation"]["usd"] == pytest.approx(2 * one_turn)
    assert second["spending"]["conversation"]["calls"] == 2
    assert second["spending"]["all_time"]["usd"] == pytest.approx(2 * one_turn)

    snap = await conv.snapshot()
    reply = snap["messages"][1]
    assert reply["cost"]["usd"] == pytest.approx(one_turn)
    assert reply["cost"]["parts_usd"]["output"] == pytest.approx(100 * 0.50 / 1e6)
    assert snap["messages"][0]["cost"] is None


async def test_stopped_reply_records_a_lower_bound(settings, store, clock):
    provider = PricedFake(["a long long long reply"], chunk_delay=0.05)
    conv = Conversation(settings, store, provider, clock=clock)
    turn = await conv.start_turn("tell me something")
    events = []
    async for event in turn.stream():
        events.append(event)
        if event["type"] == "text_delta":
            await conv.stop(turn.id)
    stopped = events[-1]
    assert stopped["type"] == "stopped"
    assert stopped["cost"]["status"] == "partial"
    assert stopped["cost"]["usd"] == pytest.approx(2_000 * 0.10 / 1e6)
    assert stopped["spending"]["conversation"]["incomplete"] == 1


async def test_totals_outlive_forgotten_transcripts(settings, store, clock):
    conv = Conversation(settings, store, PricedFake(["hey"], chunk_delay=0), clock=clock)
    await collect(await conv.start_turn("hi"))
    clock.advance(minutes=45)
    await conv.sweep()
    clock.advance(hours=4)
    await conv.sweep()
    assert (await conv.snapshot())["messages"] == []

    report = await conv.spending.report(None, "mira")
    assert report["totals"]["all_time"]["calls"] == 1
    assert report["by_character"][0]["label"] == "Mira"
    assert report["by_kind"][0]["label"] == "Replies"


async def test_demo_mode_counts_tokens_but_costs_nothing(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(["hey there"], chunk_delay=0), clock=clock)
    done = (await collect(await conv.start_turn("hi")))[-1]
    assert done["cost"]["status"] == "demo" and done["cost"]["usd"] == 0.0
    assert done["cost"]["input_tokens"] > 0
    assert done["spending"]["demo"] is True


async def test_cost_display_setting(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=clock)
    assert (await conv.snapshot())["cost_display"] == "reply"
    await conv.update_settings(cost_display="total")
    assert (await conv.snapshot())["cost_display"] == "total"
    with pytest.raises(TurnRejected):
        await conv.update_settings(cost_display="loud")


async def test_http_spending_report(settings):
    app = create_app(settings, provider=PricedFake(["hey"], chunk_delay=0))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.post("/api/turns", json={"message": "hi"})
            assert '"cost"' in r.text and '"spending"' in r.text
            report = (await client.get("/api/spending")).json()
            assert report["totals"]["conversation"]["calls"] == 1
            assert report["conversation_calls"][0]["kind"] == "reply"
            assert report["prices"]["as_of"] == "2026-10-16"
            state = (await client.get("/api/state")).json()
            assert state["spending"]["all_time"]["calls"] == 1
            assert state["messages"][1]["cost"]["status"] == "exact"
