from datetime import UTC, datetime

import httpx
import pytest

from chatty.app import create_app
from chatty.conversation import Conversation, TurnRejected
from chatty.languages import ENGLISH, HINGLISH, LANGUAGES
from chatty.personas import PERSONAS
from chatty.prompt import stable_system
from chatty.providers.fake import FakeProvider
from chatty.rhythm import analyse_turn
from chatty.store import Store
from helpers import collect

# Tests use whichever characters exist, so they survive persona changes.
ANY = next(iter(PERSONAS.values()))


@pytest.fixture
def clock():
    return lambda: datetime(2026, 10, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def store(settings):
    s = Store(settings.db_path)
    yield s
    s.close()


def test_every_character_works_in_every_language():
    for persona in PERSONAS.values():
        english = stable_system(persona, ENGLISH)
        hinglish = stable_system(persona, HINGLISH)
        assert "Language: English." in english and "Hinglish" not in english
        assert "Language: Hinglish." in hinglish and "Devanagari" in hinglish
        # Same character, same format rules; only the language section differs.
        assert persona.name in hinglish and "<pause>" in hinglish and "<split>" in hinglish


def test_hinglish_does_not_guess_genders():
    forms = {"feminine": "main thak gayi", "masculine": "main thak gaya"}
    for persona in PERSONAS.values():
        text = stable_system(persona, HINGLISH)
        assert "You don't know their gender" in text
        assert forms.get(persona.hindi_self, "you don't gender yourself") in text


def test_cast_sounds_like_itself_in_hinglish():
    for persona in PERSONAS.values():
        assert persona.hinglish is not None, persona.id
        text = stable_system(persona, HINGLISH)
        assert persona.hinglish.examples[0].reply in text
        assert persona.hinglish.thought_style in text
        assert "Your examples below are in English" not in text


def test_hinglish_distress_takes_the_careful_path():
    for msg in ["yaar jeene ka mann nahi karta", "sach mein marna chahta hoon"]:
        s = analyse_turn(msg, [], [], ANY)
        assert s.crisis, msg
    for msg in ["meri dadi guzar gayi", "bahut akela feel ho raha hai aajkal"]:
        s = analyse_turn(msg, [], [], ANY)
        assert s.delicate and not s.crisis, msg
    assert not analyse_turn("kal market gaya tha, bahut aam le aaya", [], [], ANY).delicate


def test_hinglish_closer_reads_as_closer():
    s = analyse_turn("chalo theek hai gn", [], [], ANY)
    assert any("closer" in h for h in s.hints)


async def test_language_setting_applies_from_next_reply(settings, store, clock):
    provider = FakeProvider(chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    snap = await conv.snapshot()
    assert snap["language"] == "english"
    assert [lang["id"] for lang in snap["languages"]] == list(LANGUAGES)

    await collect(await conv.start_turn("just got back from the market with way too much stuff"))
    session = (await conv.snapshot())["session_id"]
    await conv.update_settings(language="hinglish")
    events = await collect(await conv.start_turn("aaj ka din kaafi lamba tha office mein"))

    snap = await conv.snapshot()
    assert snap["language"] == "hinglish"
    # Changing language keeps the conversation going.
    assert snap["session_id"] == session
    assert "Language: English." in provider.requests[0].stable_system
    assert "Language: Hinglish." in provider.requests[1].stable_system
    said = "".join(e.get("text", "") for e in events if e["type"] == "text_delta")
    assert "ke baare mein aur batao" in said


async def test_unknown_language_is_rejected(settings, store, clock):
    conv = Conversation(settings, store, FakeProvider(chunk_delay=0), clock=clock)
    with pytest.raises(TurnRejected):
        await conv.update_settings(language="klingon")
    assert (await conv.snapshot())["language"] == "english"


async def test_hinglish_survives_switching_all_four_characters(settings, store, clock):
    provider = FakeProvider(chunk_delay=0)
    conv = Conversation(settings, store, provider, clock=clock)
    await conv.update_settings(language="hinglish")
    replies = []
    for persona in PERSONAS.values():
        await conv.update_settings(persona_id=persona.id)
        await collect(await conv.start_turn("aaj ka din kaafi lamba tha office mein"))
        request = provider.requests[-1]
        assert request.stable_system.startswith(f"You are {persona.name}.")
        assert "Language: Hinglish." in request.stable_system
        snap = await conv.snapshot()
        assert snap["language"] == "hinglish"
        said = snap["messages"][-1]["content"]
        assert "ke baare mein aur batao" in said
        replies.append(said)
        await collect(await conv.start_turn("meri dadi guzar gayi"))
        assert (await conv.snapshot())["messages"][-1]["thought"] is not None
    assert len(set(replies)) == 4


async def test_http_language_setting(settings):
    app = create_app(settings, provider=FakeProvider(chunk_delay=0))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            r = await client.patch("/api/settings", json={"language": "hinglish"})
            assert r.status_code == 200 and r.json()["language"] == "hinglish"
            r = await client.patch("/api/settings", json={"language": "french"})
            assert r.status_code == 422


def test_character_with_its_own_hinglish_voice_uses_it():
    from chatty.personas import Example, HinglishVoice

    own = ANY.model_copy(
        update={
            "hindi_self": "feminine",
            "hinglish": HinglishVoice(
                voice=["bolti kam, notice zyada"],
                thought_style="like '(hmm. ruko.)'",
                examples=[Example(user="kya haal?", reply="theek. tum batao")],
            ),
        }
    )
    hinglish = stable_system(own, HINGLISH)
    assert "bolti kam, notice zyada" in hinglish and "you: theek. tum batao" in hinglish
    assert "(hmm. ruko.)" in hinglish and "main thak gayi" in hinglish
    assert "Your examples below are in English" not in hinglish
    english = stable_system(own, ENGLISH)
    assert "theek. tum batao" not in english and ANY.examples[0].reply in english
