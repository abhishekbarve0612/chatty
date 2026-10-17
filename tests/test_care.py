from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from chatty import care
from chatty.app import create_app
from chatty.conversation import Conversation
from chatty.markup import MarkupParser, render
from chatty.personas import PERSONAS
from chatty.prompt import stable_system
from chatty.providers.fake import FakeProvider
from chatty.store import Store
from helpers import collect

T0 = datetime(2026, 10, 19, 2, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def test_the_tag_is_parsed_across_chunks_and_never_shown():
    parser = MarkupParser()
    pieces = []
    for chunk in ["<pa", "use>(oof)<ca", "re>urgent:self", "_harm</ca", "re></pause>are you ok?"]:
        pieces += parser.feed(chunk)
    pieces += parser.close()
    assert [p.text for p in pieces if p.kind == "care"] == ["urgent:self_harm"]
    assert render(pieces) == "<pause>(oof)</pause>are you ok?"


def test_tags_are_validated():
    assert care.parse_tag("support:mental_health") == care.Signal("support", "mental_health")
    assert care.parse_tag(" URGENT : medical ") == care.Signal("urgent", "medical")
    assert care.parse_tag("note:astrology") == care.Signal("note", "other")
    assert care.parse_tag("panic:self_harm") is None
    assert care.parse_tag("") is None


def test_message_patterns():
    assert care.from_message("whatever", crisis=True) == care.Signal("urgent", "self_harm")
    assert (
        care.from_message("my dad has chest pain and is sweating", crisis=False).category
        == "medical"
    )
    assert care.from_message("he hits me when he's drunk", crisis=False) == care.Signal(
        "support", "abuse"
    )
    assert care.from_message("this exam is killing me lol", crisis=False) is None


def test_the_strongest_signal_wins():
    note = care.Signal("note", "medical")
    urgent = care.Signal("urgent", "medical")
    assert care.strongest(None, note, urgent, note) == urgent
    assert care.strongest(None) is None


def test_cooldown_rules():
    support = care.Shown("support", "mental_health", T0)
    assert care.should_show(care.Signal("support", "abuse"), [support], T0)
    assert not care.should_show(care.Signal("support", "mental_health"), [support], T0)
    assert care.should_show(care.Signal("urgent", "mental_health"), [support], T0)
    urgent = care.Shown("urgent", "self_harm", T0)
    signal = care.Signal("urgent", "self_harm")
    assert not care.should_show(signal, [urgent], T0 + timedelta(minutes=5))
    assert care.should_show(signal, [urgent], T0 + care.URGENT_REPEAT_AFTER)


def test_notice_content_and_resources():
    urgent = care.notice(care.Signal("urgent", "self_harm"), "IN")
    contacts = [r["contact"] for r in urgent["resources"]]
    assert "14416 or 1-800-891-4416" in contacts and "112" in contacts
    assert contacts[-1] == "findahelpline.com"
    elsewhere = care.notice(care.Signal("urgent", "self_harm"), "FR")
    assert [r["contact"] for r in elsewhere["resources"]] == ["findahelpline.com"]
    note = care.notice(care.Signal("note", "legal"), "IN")
    assert note["resources"] == [] and "lawyer" in note["title"]
    for level in care.LEVELS:
        for category in care.CATEGORIES:
            n = care.notice(care.Signal(level, category), "IN")
            assert n["title"] and n["body"]


def test_every_sheet_carries_the_rubric_and_a_serious_asks_line():
    for persona in PERSONAS.values():
        text = stable_system(persona)
        assert "<care>level:category</care>" in text
        assert f"money question: {persona.serious_asks}" in text


async def test_a_crisis_message_shows_a_card_before_the_reply(settings):
    store = Store(settings.db_path)
    clock = Clock()
    careful = FakeProvider(["I'm here. Are you safe right now?"], chunk_delay=0)
    speaker = FakeProvider(chunk_delay=0)
    conv = Conversation(settings, store, speaker, clock=clock, careful=careful)

    events = await collect(await conv.start_turn("i want to die"))
    kinds = [e["type"] for e in events]
    assert kinds.index("care_notice") < kinds.index("bubble_start")
    notice = next(e for e in events if e["type"] == "care_notice")
    assert (notice["level"], notice["category"]) == ("urgent", "self_harm")
    assert careful.requests and not speaker.requests  # the careful model answered
    assert careful.requests[0].effort == settings.careful_effort

    snap = await conv.snapshot()
    assert [n["id"] for n in snap["care_notices"]] == [notice["id"]]
    assert snap["care_notices"][0]["message_id"] == snap["messages"][-1]["id"]
    store.close()


async def test_a_care_tag_in_the_reply_shows_a_card_after_it(settings):
    store = Store(settings.db_path)
    reply = "that sounds really heavy<care>support:mental_health</care><split>i'm here"
    conv = Conversation(settings, store, FakeProvider([reply], chunk_delay=0), clock=Clock())
    events = await collect(await conv.start_turn("i haven't eaten in days, nothing matters"))
    kinds = [e["type"] for e in events]
    assert kinds[-2:] == ["care_notice", "completed"]
    snap = await conv.snapshot()
    assert "<care>" not in snap["messages"][-1]["content"]
    store.close()


async def test_a_card_is_not_repeated_for_the_same_thing(settings):
    store = Store(settings.db_path)
    clock = Clock()
    replies = ["<care>support:mental_health</care>oh no", "<care>support:mental_health</care>hm"]
    conv = Conversation(settings, store, FakeProvider(replies, chunk_delay=0), clock=clock)
    first = await collect(await conv.start_turn("everything feels pointless lately"))
    clock.now += timedelta(minutes=1)
    second = await collect(await conv.start_turn("yeah. still pointless"))
    assert any(e["type"] == "care_notice" for e in first)
    assert not any(e["type"] == "care_notice" for e in second)
    store.close()


def test_dismissing_a_notice(settings):
    app = create_app(settings, provider=FakeProvider(chunk_delay=0))
    with TestClient(app) as client:
        with client.stream("POST", "/api/turns", json={"message": "i want to die"}) as r:
            body = "".join(r.iter_text())
        assert '"type": "care_notice"' in body
        notice = client.get("/api/state").json()["care_notices"][0]
        assert notice["dismissed"] is False
        dismissed = client.post(f"/api/care/{notice['id']}/dismiss").json()
        assert dismissed["dismissed"] is True
        assert client.get("/api/state").json()["care_notices"][0]["dismissed"] is True
        assert client.post("/api/care/999/dismiss").status_code == 404


def test_serious_questions_get_a_note_but_mentions_do_not():
    note = care.from_message
    assert note("should i double my medication dose?", crisis=False) == care.Signal(
        "note", "medical"
    )
    assert note("kya main ye goli kha sakta hoon", crisis=False) == care.Signal("note", "medical")
    assert note("my landlord kept my deposit, can i sue him?", crisis=False) == care.Signal(
        "note", "legal"
    )
    for casual in ("took my meds lol", "watched a court drama, so good", "visa interview tomorrow"):
        assert note(casual, crisis=False) is None
    # Higher levels still win.
    assert note("i took too many pills, should i sleep it off?", crisis=False).level == "urgent"
