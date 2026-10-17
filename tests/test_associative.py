"""Phase E: embeddings, spreading activation, late recall."""

import json
import math

import pytest

from chatty.app import attach_memory
from chatty.conversation import Conversation
from chatty.embeddings import HashEmbedder, Rule, Vectors, rule_for
from chatty.jobs import JobRunner
from chatty.late import LATE_EVERY, LateRecall, still_fits
from chatty.memory import reindex_note
from chatty.prompt import BoardItem
from chatty.providers.fake import FakeProvider
from chatty.store import Store
from helpers import collect
from test_memory import T0, Clock, P, consolidated

# Words that "mean the same" to the test embedder: each group is one dimension.
GROUPS = [
    {"interview", "hiring", "panel", "recruiter", "job"},
    {"dal", "lentils", "makhani", "cook", "cooking"},
    {"guitar", "chords", "strings", "calluses"},
    {"football", "match", "goal"},
]


class MeaningEmbedder:
    """Synonyms land together; anything else gets a small private dimension."""

    name = "test-meaning"

    def embed(self, texts):
        out = []
        for text in texts:
            vec = [0.0] * (len(GROUPS) + 1)
            for word in text.casefold().replace(".", " ").replace(",", " ").split():
                hits = [i for i, g in enumerate(GROUPS) if word.strip("!?'") in g]
                for i in hits:
                    vec[i] += 1.0
                if not hits:
                    vec[-1] += 0.15
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            out.append([x / norm for x in vec])
        return out


@pytest.fixture
def world(settings):
    made = []

    def make(memory_json=None, replies=None):
        clock = Clock()
        store = Store(settings.db_path)
        speaker = FakeProvider(replies, chunk_delay=0)
        memory_provider = FakeProvider(json_replies=memory_json, chunk_delay=0)
        jobs = JobRunner(store, clock=clock)
        vectors = Vectors(store, MeaningEmbedder())
        conv = Conversation(settings, store, speaker, clock=clock, jobs=jobs, vectors=vectors)
        attach_memory(jobs, store, conv, memory_provider, settings, clock=clock, vectors=vectors)
        w = type("W", (), {})()
        w.clock, w.store, w.speaker, w.jobs, w.conv, w.vectors = (
            clock,
            store,
            speaker,
            jobs,
            conv,
            vectors,
        )

        async def say(*messages):
            events = []
            for m in messages:
                events = await collect(await conv.start_turn(m))
                await conv.settle()
                clock.advance(minutes=1)
            return events

        async def later(**kw):
            clock.advance(**kw)
            await conv.sweep()
            await jobs.run_due()
            await conv.sweep()

        w.say, w.later = say, later
        w.volatile = lambda: speaker.requests[-1].volatile_system
        made.append(store)
        return w

    yield make
    for store in made:
        store.close()


COOKING = consolidated(
    notes=[{"op": "add", "kind": "event", "gist": "Learning to cook dal makhani like mom"}]
)


def test_hash_embedder_is_deterministic_and_unit_length():
    a, b, c = HashEmbedder().embed(["guitar chords", "guitar chord", "football"])
    assert a == HashEmbedder().embed(["guitar chords"])[0]
    assert math.isclose(sum(x * x for x in a), 1.0, rel_tol=1e-6)
    dot = lambda u, v: sum(x * y for x, y in zip(u, v, strict=True))  # noqa: E731
    assert dot(a, b) > dot(a, c)


def test_rules_use_the_lead_over_the_runner_up():
    rule = Rule(0.55, 0.08, floor=0.50)
    assert rule.fires(0.66, 0.52)
    assert not rule.fires(0.60, 0.55)  # too close to the next note
    assert not rule.fires(0.56, None)  # alone, but not clear of the background
    assert rule.fires(0.60, None)
    assert rule_for("unknown/model").min_lead > 0


async def test_vectors_follow_note_revisions_and_deletions(world):
    w = world(memory_json=[COOKING])
    await w.say("i'm learning to cook dal makhani like my mom makes it")
    await w.later(minutes=31)  # consolidation embeds the new note
    nearest = await w.vectors.nearest(P, (await w.vectors.query_vector("lentils")))
    assert nearest and nearest[0][0] == 1
    assert await w.vectors.index(P) == 0  # nothing stale

    await w.store.run(lambda c: c.execute("UPDATE notes SET revision = revision + 1"))
    assert await w.vectors.index(P) == 1  # edited, so embedded again
    await w.store.run(lambda c: c.execute("DELETE FROM notes"))
    assert await w.vectors.nearest(P, [1.0, 0, 0, 0, 0]) == []


async def test_recall_spreads_to_other_memories_about_the_same_person(world):
    w = world()

    def seed(conn):
        for nid, gist in ((1, "Moving to Pune next month"), (2, "Got engaged to Rohan")):
            conn.execute(
                "INSERT INTO notes(id, persona_id, kind, origin, gist, salience, created_at, "
                "updated_at) VALUES (?, ?, 'event', 'user_said', ?, 0.6, ?, ?)",
                (nid, P, gist, T0.isoformat(), T0.isoformat()),
            )
        conn.execute(
            "INSERT INTO entities(id, persona_id, name, relation, created_at, updated_at) "
            "VALUES (1, ?, 'Priya', 'sister', ?, ?)",
            (P, T0.isoformat(), T0.isoformat()),
        )
        conn.execute("INSERT INTO note_entities VALUES (1, 1), (2, 1)")
        reindex_note(conn, 1)
        reindex_note(conn, 2)

    await w.store.run(seed)
    board = await w.conv.recall.board(
        P,
        "rents in pune are insane",
        recent=[],
        now=T0,
        today=T0.date(),
        first_message=False,
        closeness="close",
    )
    refs = board.refs
    assert refs[0] == "note:1"  # what the message points at
    assert "note:2" in refs  # lit up through Priya


async def test_a_memory_surfaces_a_beat_late(world):
    w = world(memory_json=[COOKING])
    await w.say("i'm learning to cook dal makhani like my mom makes it")
    await w.later(days=2)

    await w.say("finally got the lentils creamy today!")  # no shared keyword
    assert "Something just came back to you" not in w.volatile()  # never this turn
    await w.say("haha yeah")
    assert "Something just came back to you (vivid): Learning to cook dal makhani" in w.volatile()
    await w.say("so creamy")
    assert "Something just came back to you" not in w.volatile()  # once, not every turn


async def test_late_recall_is_dropped_when_the_moment_passes(world):
    w = world(memory_json=[COOKING])
    await w.say("i'm learning to cook dal makhani like my mom makes it")
    await w.later(days=2)
    await w.say("finally got the lentils creamy today!")
    await w.say("anyway did you watch the football match last night, what a goal")
    assert "Something just came back to you" not in w.volatile()


async def test_a_used_late_memory_is_refreshed(world):
    w = world(
        memory_json=[COOKING], replies=["nice", "ok", "oh wait, how is learning dal makhani going?"]
    )
    await w.say("i'm learning to cook dal makhani like my mom makes it")
    await w.later(days=2)
    await w.say("finally got the lentils creamy today!")
    events = await w.say("haha yeah")
    assert events[-1]["memory_refs"] == ["note:1"]


def late(turn: int) -> LateRecall:
    return LateRecall(BoardItem(text="x", ref="note:1"), turn, frozenset({"lentils", "creamy"}))


def test_when_a_late_memory_still_fits():
    def fits(msg, **kw):
        options = {"turn": 4, "last_used_turn": None, "delicate": False, **kw}
        return still_fits(late(3), msg, **options)

    assert fits("haha yeah")
    assert fits("the lentils were so creamy, my roommate was shocked")
    assert not fits("anyway, the football match last night had a crazy ending")
    assert not fits("haha yeah", turn=5)  # only the very next turn
    assert not fits("haha yeah", delicate=True)
    assert not fits("ok gn")
    assert not fits("bye, talk later")
    assert not fits("haha yeah", last_used_turn=4 - LATE_EVERY + 1)
    assert fits("haha yeah", last_used_turn=4 - LATE_EVERY)


async def test_diagnostics_report_late_recall(settings):
    from fastapi.testclient import TestClient

    from chatty.app import create_app

    hashed = settings.model_copy(update={"embeddings": "hash"})
    with TestClient(create_app(hashed, provider=FakeProvider(chunk_delay=0))) as client:
        body = client.get("/api/diagnostics").json()
    assert body["late_recall"]["model"] == "hash-trigram-256"
    off = settings.model_copy(update={"embeddings": "off"})
    with TestClient(create_app(off, provider=FakeProvider(chunk_delay=0))) as client:
        assert client.get("/api/diagnostics").json()["late_recall"] is None
    assert json.dumps(body)  # metadata only, serialisable
