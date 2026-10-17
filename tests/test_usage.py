"""The LLM call log: every model request, its outcome, timing and cost."""

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from chatty.app import create_app
from chatty.conversation import Conversation
from chatty.pricing import UsagePart
from chatty.providers.base import ProviderError
from chatty.spending import Spending
from chatty.store import CallFilter, Store
from helpers import PricedFake, collect

T0 = datetime(2026, 10, 15, 20, 0, tzinfo=UTC)  # 01:30 on Oct 16 in India
KOLKATA = ZoneInfo("Asia/Kolkata")
HAIKU = UsagePart("claude-haiku-5-5", input_tokens=10_000, output_tokens=1_000)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def store(settings):
    s = Store(settings.db_path)
    yield s
    s.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def spending(store, clock):
    return Spending(store, tz=KOLKATA, clock=clock, demo=False)


async def test_background_job_is_tracked_even_when_it_fails(spending):
    async with spending.track("consolidation", session_id="s1") as call:
        call.usage = (HAIKU,)
        call.effort = "low"
    assert call.recorded.id is not None
    logged = await spending.call(call.recorded.id)
    assert logged["kind"] == "consolidation" and logged["kind_label"] == "Memory consolidation"
    assert logged["background"] is True and logged["outcome"] == "completed"
    assert logged["usd"] == pytest.approx(10_000 * 0.10 / 1e6 + 1_000 * 0.50 / 1e6)
    assert logged["duration_ms"] >= 0 and logged["effort"] == "low"

    with pytest.raises(ProviderError):
        async with spending.track("gist_fold") as failing:
            failing.usage = (UsagePart("claude-haiku-5-5", input_tokens=500),)
            raise ProviderError("rate_limited", "busy", retryable=True)
    logged = await spending.call(failing.recorded.id)
    assert logged["outcome"] == "error" and logged["error_code"] == "rate_limited"
    assert logged["status"] == "partial"  # input was billed, output unknown


async def test_unknown_kinds_count_as_background(spending):
    async with spending.track("some_new_job") as call:
        call.usage = (HAIKU,)
    logged = await spending.call(call.recorded.id)
    assert logged["background"] is True and logged["kind_label"] == "Some new job"


async def test_reply_outcomes_are_logged(settings, store, clock):
    conv = Conversation(
        settings, store, PricedFake(["hey", "a long long reply"], chunk_delay=0.03), clock=clock
    )
    done = (await collect(await conv.start_turn("hi")))[-1]
    assert done["cost"]["call_id"] is not None

    turn = await conv.start_turn("tell me more")
    async for event in turn.stream():
        if event["type"] == "text_delta":
            await conv.stop(turn.id)

    log = (await conv.spending.calls(CallFilter()))["items"]
    assert [c["outcome"] for c in log] == ["stopped", "completed"]
    assert all(c["kind"] == "reply" and c["background"] is False for c in log)
    assert all(c["effort"] == "low" and c["duration_ms"] is not None for c in log)
    assert log[1]["id"] == done["cost"]["call_id"]


async def test_failed_reply_is_logged_with_its_error(settings, store, clock):
    class Broken(PricedFake):
        async def stream(self, request):
            async for event in super().stream(request):
                if event.kind == "usage":
                    yield event
                    raise ProviderError("provider_unreachable", "down", retryable=True)

    conv = Conversation(settings, store, Broken(["x"], chunk_delay=0), clock=clock)
    error = (await collect(await conv.start_turn("hi")))[-1]
    assert error["type"] == "error"
    logged = await conv.spending.call(error["cost"]["call_id"])
    assert logged["outcome"] == "error" and logged["error_code"] == "provider_unreachable"


async def test_summary_splits_direct_messages_from_background_work(settings, store, clock):
    conv = Conversation(settings, store, PricedFake(["a", "b"], chunk_delay=0), clock=clock)
    conv.spending = Spending(store, tz=KOLKATA, clock=clock, demo=False)
    await collect(await conv.start_turn("one"))
    await collect(await conv.start_turn("two"))
    async with conv.spending.track("consolidation") as call:
        call.usage = (HAIKU,)

    summary = await conv.spending.summary()
    assert summary["overall"]["calls"] == 3
    assert summary["foreground"]["calls"] == 2
    assert summary["background"]["calls"] == 1
    assert summary["overall"]["usd"] == pytest.approx(
        summary["foreground"]["usd"] + summary["background"]["usd"]
    )
    kinds = {row["key"]: row for row in summary["by_kind"]}
    assert kinds["reply"]["calls"] == 2 and kinds["reply"]["label"] == "Replies"
    assert kinds["consolidation"]["background"] is True
    assert {row["key"]: row["calls"] for row in summary["by_outcome"]} == {"completed": 3}
    labels = {row["key"]: row["label"] for row in summary["by_character"]}
    assert labels == {"shinchan": "Shin-chan", None: "No character"}
    # 20:00 UTC on Oct 15 is already Oct 16 in Asia/Kolkata.
    assert [row["key"] for row in summary["by_day"]] == ["2026-10-16"]
    assert summary["prices"]["as_of"] == "2026-10-16"


async def test_summary_window_and_daily_buckets(spending, clock):
    for hours in (0, 30, 54):
        clock.now = T0 + timedelta(hours=hours)
        async with spending.track("consolidation") as call:
            call.usage = (HAIKU,)
    summary = await spending.summary(days=7)
    assert [row["key"] for row in summary["by_day"]] == ["2026-10-16", "2026-10-17", "2026-10-18"]
    windowed = await spending.summary(since=T0 + timedelta(hours=24))
    assert windowed["overall"]["calls"] == 2


async def test_call_log_pages_newest_first_and_filters(spending):
    for kind in ("consolidation", "gist_fold", "consolidation"):
        async with spending.track(kind) as call:
            call.usage = (HAIKU,)
    first = await spending.calls(CallFilter(), limit=2)
    assert [c["kind"] for c in first["items"]] == ["consolidation", "gist_fold"]
    rest = await spending.calls(CallFilter(), limit=2, before_id=first["next_before_id"])
    assert [c["kind"] for c in rest["items"]] == ["consolidation"] and rest[
        "next_before_id"
    ] is None
    only = await spending.calls(CallFilter(kind="gist_fold"))
    assert len(only["items"]) == 1


async def test_live_feed_sees_every_call(spending):
    async with spending.events.subscribe({"usage"}) as queue:
        async with spending.track("consolidation") as call:
            call.usage = (HAIKU,)
        kind, event = await asyncio.wait_for(queue.get(), timeout=1)
    assert kind == "usage"
    assert event["call"]["id"] == call.recorded.id
    assert event["overall"]["background"]["calls"] == 1
    assert event["overall"]["all"]["calls"] == 1


def test_older_databases_gain_the_new_columns(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE spend (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, created_at TEXT NOT NULL,
            session_id TEXT, persona_id TEXT, message_id INTEGER, model TEXT,
            status TEXT NOT NULL, usd REAL, uncached_usd REAL,
            input_tokens INTEGER NOT NULL DEFAULT 0, cache_write_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER,
            input_usd REAL, cache_write_usd REAL, cache_read_usd REAL, output_usd REAL);
        INSERT INTO spend(kind, created_at, status, usd)
            VALUES ('reply', '2026-10-16T00:00:00+00:00', 'exact', 0.001);
        """
    )
    conn.close()
    store = Store(path)
    try:
        columns = {r[1] for r in store._conn.execute("PRAGMA table_info(spend)")}
        assert {"background", "outcome", "error_code", "duration_ms", "effort"} <= columns
        row = store._conn.execute("SELECT outcome, background FROM spend").fetchone()
        assert tuple(row) == ("unrecorded", 0)
    finally:
        store.close()


async def test_http_usage_endpoints(settings):
    app = create_app(settings, provider=PricedFake(["hey", "again"], chunk_delay=0))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/api/turns", json={"message": "private message foxglove 791"})
            await client.post("/api/turns", json={"message": "private message marigold 482"})

            summary = (await client.get("/api/usage/summary")).json()
            assert summary["foreground"]["calls"] == 2 and summary["background"]["calls"] == 0

            page = (await client.get("/api/usage/calls", params={"limit": 1})).json()
            assert len(page["items"]) == 1 and page["next_before_id"] is not None
            filtered = (await client.get("/api/usage/calls", params={"background": "true"})).json()
            assert filtered["items"] == []

            one = await client.get(f"/api/usage/calls/{page['items'][0]['id']}")
            assert one.json()["kind_label"] == "Replies"
            assert (await client.get("/api/usage/calls/9999")).status_code == 404

            csv = await client.get("/api/usage/calls.csv")
            assert csv.headers["content-type"].startswith("text/csv")
            lines = csv.text.strip().splitlines()
            assert lines[0].startswith("id,created_at,kind") and len(lines) == 3
            assert "private message foxglove 791" not in csv.text
            assert "private message marigold 482" not in csv.text
            assert "content" not in lines[0].split(",")  # no transcript columns

            bad = await client.get("/api/usage/summary", params={"days": 0})
            assert bad.status_code == 422
