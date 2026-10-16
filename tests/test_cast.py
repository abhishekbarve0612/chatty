"""Character selection must isolate context and preserve pre-cast usage history."""

import httpx
import pytest

from chatty.app import create_app
from chatty.conversation import Conversation
from chatty.pricing import UsagePart
from chatty.providers.fake import FakeProvider
from chatty.store import Store
from helpers import collect
from test_conversation import T0


@pytest.mark.parametrize("persona_id", ["shinchan", "chung-myung", "frieren", "maomao"])
async def test_demo_grief_does_not_trigger_studying_jokes(settings, persona_id):
    store = Store(settings.db_path)
    try:
        conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=lambda: T0)
        await conv.update_settings(persona_id=persona_id)
        await collect(await conv.start_turn("My friend died while we were studying together"))
        reply = (await conv.snapshot())["messages"][-1]
        assert reply["thought"] is not None
        assert "excuses" not in reply["content"]
        assert "book should study you" not in reply["content"]
    finally:
        store.close()


async def test_state_offers_four_characters_and_each_sends_its_own_voice(settings):
    provider = FakeProvider(chunk_delay=0)
    app = create_app(settings, provider=provider)
    cast = {
        "shinchan": "Shin-chan",
        "chung-myung": "Chung Myung",
        "frieren": "Frieren",
        "maomao": "Maomao",
    }
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            state = (await client.get("/api/state")).json()
            assert {p["id"]: p["name"] for p in state["personas"]} == cast
            replies = []
            for persona_id, name in cast.items():
                changed = await client.patch("/api/settings", json={"persona_id": persona_id})
                assert changed.status_code == 200
                assert changed.json()["messages"] == []
                await client.post("/api/turns", json={"message": "I skipped studying again"})
                prompt = provider.requests[-1].stable_system
                assert prompt.startswith(f"You are {name}.")
                assert "This is the first time you two are talking." in (
                    provider.requests[-1].volatile_system
                )
                current = (await client.get("/api/state")).json()
                replies.append(current["messages"][-1]["content"])
                assert current["spending"]["character"]["calls"] == 1
            assert len(set(replies)) == 4


@pytest.mark.parametrize("legacy_id", ["mira", "jules", "sam"])
@pytest.mark.parametrize("entry", ["snapshot", "send"])
async def test_retired_character_session_cannot_be_relabelled(settings, legacy_id, entry):
    store = Store(settings.db_path)
    try:
        await store.set_setting("persona_id", legacy_id)
        await store.open_session("legacy", legacy_id, T0)
        await store.add_message("legacy", "user", "private old conversation", T0)
        provider = FakeProvider(chunk_delay=0)
        conv = Conversation(settings, store, provider, clock=lambda: T0)
        await conv.spending.record(
            "reply",
            (UsagePart("fake", input_tokens=40, output_tokens=10),),
            persona_id=legacy_id,
            session_id="legacy",
        )
        if entry == "send":
            await collect(await conv.start_turn("hello new character"))
            assert "private old conversation" not in str(provider.requests[-1])
        snap = await conv.snapshot()
        assert snap["persona_id"] == "shinchan"
        assert snap["session_id"] != "legacy"
        assert all(m["content"] != "private old conversation" for m in snap["messages"])
        assert (await store.get_session("legacy")).ended_at is not None
        assert len(await store.messages("legacy")) == 1
        summary = await conv.spending.summary()
        legacy = next(row for row in summary["by_character"] if row["key"] == legacy_id)
        assert legacy["label"] == {"mira": "Mira", "jules": "Jules", "sam": "Sam"}[legacy_id]
        assert legacy["calls"] == 1
        assert snap["spending"]["character"]["calls"] == (1 if entry == "send" else 0)
    finally:
        store.close()
