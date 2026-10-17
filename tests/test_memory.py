import json
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from chatty.app import attach_memory, create_app
from chatty.consolidation import _due
from chatty.conversation import Conversation
from chatty.jobs import JobRunner
from chatty.personas import DEFAULT_PERSONA_ID as P
from chatty.prompt import slow_system
from chatty.providers.fake import FakeProvider
from chatty.recall import fts_query, terms, used_refs
from chatty.store import CallFilter, Store
from helpers import collect

T0 = datetime(2026, 10, 19, 20, 0, tzinfo=UTC)  # a Monday


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class World:
    """A conversation with memory jobs on a fake clock, like the app wires it."""

    def __init__(self, settings, *, replies=None, memory_json=None) -> None:
        self.clock = Clock()
        self.store = Store(settings.db_path)
        self.speaker = FakeProvider(replies, chunk_delay=0)
        self.memory_provider = FakeProvider(json_replies=memory_json, chunk_delay=0)
        self.jobs = JobRunner(self.store, clock=self.clock)
        self.conv = Conversation(
            settings, self.store, self.speaker, clock=self.clock, jobs=self.jobs
        )
        attach_memory(
            self.jobs, self.store, self.conv, self.memory_provider, settings, clock=self.clock
        )

    async def say(self, *messages: str) -> list[dict]:
        events: list[dict] = []
        for m in messages:
            events = await collect(await self.conv.start_turn(m))
            self.clock.advance(minutes=1)
        return events

    async def later(self, **kw) -> None:
        self.clock.advance(**kw)
        await self.conv.sweep()
        await self.jobs.run_due()
        await self.conv.sweep()

    @property
    def volatile(self) -> str:
        return self.speaker.requests[-1].volatile_system

    @property
    def slow(self) -> str:
        return self.speaker.requests[-1].slow_system


@pytest.fixture
def world(settings):
    worlds: list[World] = []

    def make(**kw) -> World:
        w = World(settings, **kw)
        worlds.append(w)
        return w

    yield make
    for w in worlds:
        w.store.close()


def consolidated(**parts) -> str:
    return json.dumps(
        {
            "notes": parts.get("notes", []),
            "threads": parts.get("threads", []),
            "canon": parts.get("canon", []),
            "relationship": parts.get("relationship", {}),
            "summary": parts.get("summary", ""),
            "fade": parts.get("fade", []),
            **({"forget": parts["forget"]} if "forget" in parts else {}),
        }
    )


INTERVIEW = consolidated(
    notes=[
        {
            "op": "add",
            "kind": "event",
            "origin": "user_said",
            "gist": "Has a backend interview at Razorpay on Thursday",
            "detail": "Nervous about the system design round.",
            "salience": 0.7,
            "entities": [{"name": "Priya", "kind": "person", "relation": "sister"}],
        }
    ],
    threads=[{"op": "add", "summary": "Razorpay interview", "due_on": "2026-10-22"}],
    canon=[{"kind": "opinion", "content": "Thinks mornings are a punishment invented by bakers"}],
    relationship={"support_style": "vent", "boundaries_add": ["don't bring up my ex"]},
    summary="They told me about the Razorpay interview and went to bed nervous.",
)


async def test_a_finished_conversation_becomes_memory(world):
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "my sister priya says relax")
    await w.later(minutes=31)

    request = w.memory_provider.worker_requests[0]
    assert "Conversation date: Monday 19 October 2026" in request.prompt
    assert "them: so my interview at razorpay is on thursday" in request.prompt

    report = (await w.conv.snapshot())["memory"]
    assert report["notes"] == 1 and report["threads_open"] == 1 and not report["pending"]
    notes = await w.conv.memory.notes(P)
    assert notes[0].names == ("Priya",)
    rel = await w.conv.memory.relationship(P)
    assert (rel.sessions, rel.exchanges, rel.support_style) == (1, 2, "vent")
    assert rel.boundaries == ("don't bring up my ex",)
    assert rel.last_summary.startswith("They told me")
    session = await w.store.latest_ended_session(P)
    assert session.consolidation == "done"
    calls = await w.store.list_calls(CallFilter(kind="consolidation"), limit=5)
    assert len(calls) == 1 and calls[0]["background"]


async def test_small_talk_is_counted_but_not_sent_to_a_model(world):
    w = world()
    await w.say("hi", "ok gn")
    await w.later(minutes=31)
    assert w.memory_provider.worker_requests == []
    rel = await w.conv.memory.relationship(P)
    assert rel.sessions == 1
    assert (await w.store.latest_ended_session(P)).consolidation == "skipped"


async def test_recall_brings_memory_back_days_later(world):
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(days=1)

    await w.say("priya called me today")
    assert "Has a backend interview at Razorpay" in w.volatile  # through the person
    assert "Thinks mornings are a punishment invented by bakers" in w.slow
    assert "don't bring up my ex" in w.slow
    assert "mostly want to be heard" in w.slow
    # The transcript was light and is gone; the remembered summary stands in for it.
    assert "How your last conversation ended" not in w.volatile
    assert "Last time you talked (1 day ago), roughly: They told me" in w.volatile


async def test_a_due_thread_opens_the_next_conversation(world):
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(days=3)  # Thursday evening
    await w.say("hey")
    assert "Razorpay interview (that's today" in w.volatile


async def test_a_used_memory_is_refreshed_and_reported(world):
    w = world(
        memory_json=[INTERVIEW], replies=["ok", "ok", "wait, how did the Razorpay interview go?"]
    )
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(days=4)

    events = await w.say("hey")
    completed = events[-1]
    assert completed["type"] == "completed"
    assert completed["memory_refs"] == ["thread:1"]
    thread = (await w.conv.memory.threads(P, ("asked",)))[0]
    assert thread.last_asked_at is not None
    snap = await w.conv.snapshot()
    assert snap["messages"][-1]["memory_refs"] == ["thread:1"]


async def test_memory_stays_with_its_character(world, settings):
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(minutes=31)
    await w.conv.update_settings(persona_id="maomao" if P != "maomao" else "frieren")
    await w.say("razorpay interview thoughts?")
    assert "Razorpay" not in w.volatile.split("For this reply")[0].replace(
        "razorpay interview thoughts?", ""
    )
    assert "theatre" not in w.slow


async def test_invalid_output_changes_nothing(world):
    w = world(memory_json=["{not json", '{"notes": "nope"}', "still bad", "also bad"])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(minutes=31)
    assert await w.conv.memory.notes(P) == []
    session = await w.store.latest_ended_session(P)
    assert session.consolidation == "pending"  # retrying
    await w.later(minutes=5)
    assert (await w.store.get_job(f"consolidation:{session.id}")).status == "failed"
    assert await w.conv.memory.notes(P) == []
    # Failed for good, so the transcript follows its normal window (3 h for a light chat).
    await w.later(hours=3)
    assert await w.store.get_session(session.id) is None


async def test_memory_survives_days_offline(world):
    """Laptop closed for a week: the conversation is remembered before it's forgotten."""
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    w.clock.advance(days=7)
    await w.conv.sweep()  # first sweep after waking: ends it, but must not purge it yet
    session = await w.store.latest_ended_session(P)
    assert session is not None and session.consolidation == "pending"
    await w.jobs.run_due()
    await w.conv.sweep()
    notes = await w.conv.memory.notes(P)
    assert len(notes) == 1
    assert await w.store.get_session(session.id) is None
    # Dated by the conversation, so it has already aged a week: salience 0.7 gives a
    # 16.8-day time constant, so exp(-7 / 16.8) is about 0.66 rather than a fresh 1.0.
    assert notes[0].created_at < T0 + timedelta(minutes=5)
    assert 0.6 < notes[0].activation(w.clock.now) < 0.7


async def test_a_stuck_consolidation_cannot_hold_a_transcript_forever(world):
    w = world()
    w.jobs._handlers.clear()  # nothing will ever run the job
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(hours=4)
    session = await w.store.latest_ended_session(P)
    assert await w.store.get_session(session.id) is not None
    await w.later(days=3, hours=1)
    assert await w.store.get_session(session.id) is None


async def test_updates_need_a_known_note_at_the_revision_that_was_shown(world):
    first = consolidated(
        notes=[{"op": "add", "gist": "Loves rainy evenings", "kind": "preference"}]
    )
    second = consolidated(
        notes=[
            {
                "op": "update",
                "id": 1,
                "gist": "Loves rainy evenings with chai",
                "kind": "preference",
            },
            {"op": "update", "id": 99, "gist": "an invented note", "kind": "fact"},
        ]
    )
    w = world(memory_json=[first, second])
    await w.say("i really love rainy evenings, they calm me down")
    await w.later(minutes=31)
    await w.say("rainy evenings are better with chai honestly")
    await w.later(minutes=31)
    notes = await w.conv.memory.notes(P)
    assert [n.gist for n in notes] == ["Loves rainy evenings with chai"]
    assert notes[0].revision == 2


async def test_long_conversations_fold_their_start(world, settings):
    w = world()
    w.conv._settings = settings.model_copy(update={"recent_context_chars": 1_000})
    for i in range(14):
        await w.say(f"message {i} " + "about the garden and the tomatoes " * 4)
    await w.jobs.run_due()
    await w.say("anyway")
    assert "Earlier in this conversation, roughly: They chatted" in w.volatile
    calls = await w.store.list_calls(CallFilter(kind="gist_fold"), limit=5)
    assert calls


async def test_stale_threads_archive_without_resolving(world):
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(days=40)
    assert await w.conv.memory.threads(P, ("open", "asked")) == []
    assert len(await w.conv.memory.threads(P, ("archived",))) == 1


async def test_recall_is_fast_with_many_notes(world):
    w = world()

    def seed(conn):
        for i in range(2_000):
            cur = conn.execute(
                "INSERT INTO notes(persona_id, kind, origin, gist, detail, created_at, updated_at)"
                " VALUES (?, 'fact', 'user_said', ?, ?, ?, ?)",
                (
                    P,
                    f"note {i} about topic{i % 50} and things",
                    "detail " * 10,
                    T0.isoformat(),
                    T0.isoformat(),
                ),
            )
            conn.execute(
                "INSERT INTO notes_fts(rowid, gist, detail, names) VALUES (?, ?, ?, '')",
                (cur.lastrowid, f"note {i} about topic{i % 50} and things", "detail " * 10),
            )

    await w.store.run(seed)
    for _ in range(20):
        start = time.monotonic()
        board = await w.conv.recall.board(
            P,
            "what about topic7 and topic12 again",
            recent=["earlier topic3"],
            now=T0,
            today=T0.date(),
            first_message=False,
        )
        assert (time.monotonic() - start) < 0.2
    assert board.items
    timings = sorted(w.conv.recall.timings_ms)
    assert timings[int(len(timings) * 0.95) - 1] < 50


def test_search_terms_never_become_fts_syntax():
    words = terms('my "interview" OR NEAR(x) * ka kal at razorpay!!')
    assert "razorpay" in words and "interview" in words
    assert "ka" not in words and "kal" not in words
    assert fts_query(['a"b']) == '"a""b"'


def test_due_dates_must_be_plausible():
    day = date(2026, 10, 19)
    assert _due("2026-10-22", day) == "2026-10-22"
    assert _due("thursday", day) is None
    assert _due("2026-02-30", day) is None
    assert _due("2031-01-01", day) is None


def test_used_refs_is_conservative():
    from chatty.prompt import BoardItem

    board = [
        BoardItem(text="x", ref="note:1", names=["priya"], keys=["sister"]),
        BoardItem(text="y", ref="note:2", keys=["interview", "razorpay"]),
        BoardItem(text="z", ref="note:3", keys=["garden", "tomatoes"]),
    ]
    reply = "How's Priya? And did the Razorpay interview happen? I love gardens."
    assert used_refs(board, reply) == ["note:1", "note:2"]


def test_slow_context_is_empty_for_strangers_and_stable_otherwise():
    assert (
        slow_system(
            sessions=0,
            first_met=None,
            support_style="unknown",
            nicknames=(),
            boundaries=(),
            canon=[],
        )
        == ""
    )
    text = slow_system(
        sessions=3,
        first_met=T0,
        support_style="advice",
        nicknames=("chief",),
        boundaries=("my ex",),
        canon=["Hates mornings"],
    )
    assert "talked 3 times since October 2026" in text
    assert "chief" in text and "- my ex" in text and "- Hates mornings" in text


def test_memory_endpoint(settings):
    with TestClient(create_app(settings, provider=FakeProvider(chunk_delay=0))) as client:
        body = client.get("/api/memory").json()
        assert body["persona_id"] == P
        assert body["notes"] == [] and body["relationship"]["sessions"] == 0
        assert client.get("/api/memory?persona_id=nobody").status_code == 422
        state = client.get("/api/state").json()
        assert state["memory"] == {
            "enabled": True,
            "notes": 0,
            "threads_open": 0,
            "last_consolidated_at": None,
            "pending": False,
            "requests_pending": 0,
            "closeness_level": "new",
        }
        assert client.get("/api/diagnostics").json()["recall"]["samples"] == 0


def test_the_last_summary_fades_after_two_weeks():
    from chatty.prompt import VolatileContext, volatile_system

    def context(days: int) -> str:
        return volatile_system(
            VolatileContext(
                now_local=T0 + timedelta(days=days),
                since_last_chat=timedelta(days=days),
                mid_conversation=False,
                board=[],
                previous_tail=[],
                previous_ended=None,
                hints=(),
                last_summary="We laughed about the cat.",
                last_summary_at=T0,
            )
        )

    assert "We laughed about the cat." in context(13)
    assert "We laughed about the cat." not in context(15)


async def test_canon_that_carries_their_details_is_dropped(world):
    leaky = consolidated(
        notes=[{"op": "add", "kind": "preference", "gist": "Their favourite colour is teal"}],
        canon=[
            {"kind": "self_fact", "content": "Remembers that their favourite colour is teal"},
            {"kind": "self_fact", "content": "Said they'd quiz the user about colours"},
            {"kind": "promise", "content": "Will ask about teal next time"},
            {"kind": "self_fact", "content": "Own favourite colour is the white of plum blossoms"},
        ],
    )
    w = world(memory_json=[leaky])
    await w.say("random fact about me, my favourite colour is teal")
    await w.later(minutes=31)
    canon = [c.content for c in await w.conv.memory.canon(P)]
    assert canon == ["Own favourite colour is the white of plum blossoms"]
    assert len(await w.conv.memory.notes(P)) == 1
