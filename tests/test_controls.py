"""Phase F: memory controls, chat requests, "why did this come up?", app events."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from chatty.app import create_app
from chatty.errors import TurnRejected
from chatty.late import LateRecall
from chatty.personas import PERSONAS
from chatty.prompt import BoardItem
from chatty.providers.fake import FakeProvider
from chatty.rhythm import analyse_turn
from chatty.store import Store
from test_memory import INTERVIEW, P, World, consolidated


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


async def remembered(w: World) -> None:
    await w.say("so my interview at razorpay is on thursday", "my sister priya says relax")
    await w.later(minutes=31)


async def consolidation_in_flight(w: World) -> asyncio.Task:
    """End the conversation and hold its consolidation call open (it has read its
    context). Set w.memory_provider.release to let it finish."""
    w.memory_provider.release.clear()
    w.clock.advance(minutes=31)
    await w.conv.sweep()
    calls = len(w.memory_provider.worker_requests)
    running = asyncio.create_task(w.jobs.run_due())
    while len(w.memory_provider.worker_requests) == calls:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    return running


async def table(w: World, sql: str) -> list:
    return [tuple(r) for r in await w.store.run(lambda c: c.execute(sql).fetchall())]


# notes


async def test_editing_a_note_checks_its_revision_and_reindexes_it(world):
    w = world(memory_json=[INTERVIEW])
    await remembered(w)
    controls = w.conv.controls
    with pytest.raises(TurnRejected) as stale:
        await controls.edit_note(1, revision=7, gist="nope")
    assert (stale.value.status, stale.value.code) == (409, "stale_revision")

    await w.store.run(lambda c: c.execute("UPDATE notes SET gist_rung = 2 WHERE id = 1"))
    note = await controls.edit_note(
        1, revision=1, gist="Has an interview at Zerodha on Thursday", pinned=True
    )
    assert note["revision"] == 2 and note["pinned"] and note["blur"] == 0
    assert note["vividness_label"] == "Remembers clearly"
    hits = await w.conv.memory.search(P, '"zerodha"')
    assert [n.id for n, _ in hits] == [1]
    assert await w.conv.memory.search(P, '"razorpay"') == []
    with pytest.raises(TurnRejected) as missing:
        await controls.edit_note(99, revision=1, gist="x")
    assert missing.value.status == 404
    with pytest.raises(TurnRejected):
        await controls.edit_note(1, revision=2, gist="   ")


async def test_deleting_a_note_leaves_nothing_behind(world):
    w = world(memory_json=[INTERVIEW])
    await remembered(w)
    assert await table(w, "SELECT name FROM entities") == [("Priya",)]

    assert await w.conv.controls.delete_note(1) == {"deleted": "note:1", "persona_id": P}
    assert await table(w, "SELECT * FROM notes") == []
    assert await table(w, "SELECT rowid FROM notes_fts") == []
    assert await table(w, "SELECT * FROM note_entities") == []
    assert await table(w, "SELECT * FROM entities") == []  # nobody mentions Priya now

    await w.say("priya says the razorpay interview went fine")
    assert "Has a backend interview" not in w.volatile
    with pytest.raises(TurnRejected):
        await w.conv.controls.delete_note(1)


async def test_a_deletion_wins_over_a_consolidation_in_flight(world):
    later = consolidated(
        notes=[{"op": "update", "id": 1, "gist": "Interview at Razorpay went well"}],
        fade=[{"id": 1, "gist": "Had some interview"}],
    )
    w = world(memory_json=[INTERVIEW, later])
    await remembered(w)
    await w.say("the razorpay interview went really well")
    running = await consolidation_in_flight(w)

    await w.conv.controls.delete_note(1)
    w.memory_provider.release.set()
    await running
    assert await w.conv.memory.notes(P) == []
    assert await table(w, "SELECT rowid FROM notes_fts") == []


async def test_a_held_late_memory_is_dropped_when_deleted(world):
    w = world(memory_json=[INTERVIEW])
    await remembered(w)
    await w.say("hey")
    session = (await w.conv.snapshot())["session_id"]
    held = LateRecall(BoardItem(text="Razorpay interview", ref="note:1"), 1, frozenset())
    w.conv._late[session] = held
    await w.conv.controls.edit_note(1, revision=1, pinned=True)
    assert session not in w.conv._late  # an edit invalidates it too
    w.conv._late[session] = held
    await w.conv.controls.delete_note(1)
    assert w.conv._late == {}


# threads and boundaries


async def test_threads_can_be_resolved_dismissed_or_moved(world):
    w = world(memory_json=[INTERVIEW])
    await remembered(w)
    controls = w.conv.controls
    from datetime import date

    moved = await controls.edit_thread(1, revision=1, changes={"due_on": date(2026, 10, 29)})
    assert moved["due_on"] == "2026-10-29" and moved["revision"] == 2
    cleared = await controls.edit_thread(1, revision=2, changes={"due_on": None})
    assert cleared["due_on"] is None
    done = await controls.edit_thread(
        1, revision=3, changes={"status": "resolved", "outcome": "Got the offer"}
    )
    assert (done["status"], done["outcome"]) == ("resolved", "Got the offer")
    with pytest.raises(TurnRejected) as stale:
        await controls.edit_thread(1, revision=3, changes={"status": "dismissed"})
    assert stale.value.status == 409
    with pytest.raises(TurnRejected):
        await controls.edit_thread(1, revision=4, changes={"status": "archived"})


async def test_a_removed_boundary_is_not_brought_back_by_an_echo(world):
    echo = consolidated(relationship={"boundaries_add": ["don't bring up my ex", "no work talk"]})
    w = world(memory_json=[INTERVIEW, echo])
    await remembered(w)
    controls = w.conv.controls
    added = await controls.add_boundary(P, "my dad")
    assert added["boundaries"] == ["don't bring up my ex", "my dad"]
    assert (await controls.add_boundary(P, "MY DAD"))["boundaries"] == added["boundaries"]

    await w.say("ugh work was long today, the standup dragged forever")
    running = await consolidation_in_flight(w)
    removed = await controls.remove_boundary(P, 0)
    w.memory_provider.release.set()
    await running
    assert removed["boundaries"] == ["my dad"]
    rel = await w.conv.memory.relationship(P)
    assert rel.boundaries == ("my dad", "no work talk")
    with pytest.raises(TurnRejected) as bad:
        await controls.remove_boundary(P, 5)
    assert bad.value.status == 404
    with pytest.raises(TurnRejected) as stale:
        await controls.remove_boundary(P, 0, revision=0)
    assert stale.value.status == 409


# settings and forgetting everything


async def test_memory_off_forms_and_uses_nothing_but_keeps_boundaries(world):
    w = world(memory_json=[INTERVIEW])
    await remembered(w)
    await w.conv.controls.set_enabled(P, False)
    assert (await w.conv.snapshot())["memory"]["enabled"] is False

    await w.say("priya and i talked about the razorpay interview all evening")
    assert "Has a backend interview" not in w.volatile
    assert "Last time you talked" not in w.volatile
    assert "don't bring up my ex" in w.slow  # boundaries always hold
    assert "You two have talked" not in w.slow
    await w.later(minutes=31)
    assert len(w.memory_provider.worker_requests) == 1  # not consolidated
    assert (await w.store.latest_ended_session(P)).consolidation is None

    await w.conv.controls.set_enabled(P, True)
    await w.say("priya called")
    assert "Has a backend interview" in w.volatile


async def test_memory_off_still_honours_requests_made_in_chat(world):
    forget = consolidated(
        notes=[{"op": "add", "gist": "a new thing that must not be kept"}],
        forget={"notes": [1]},
        relationship={"boundaries_add": ["my job search"]},
    )
    w = world(memory_json=[INTERVIEW, forget])
    await remembered(w)
    await w.conv.controls.set_enabled(P, False)
    await w.say("please forget about the razorpay interview")
    await w.later(minutes=31)
    assert await w.conv.memory.notes(P) == []
    assert "my job search" in (await w.conv.memory.relationship(P)).boundaries


async def test_forgetting_everything_wins_over_a_consolidation_in_flight(world):
    w = world(memory_json=[INTERVIEW, INTERVIEW])
    await remembered(w)
    await w.say("the razorpay interview is tomorrow, priya is coming over")
    running = await consolidation_in_flight(w)

    result = await w.conv.forget_everything(P)
    assert result["forgot"]["notes"] == 1 and result["forgot"]["conversations"] == 2
    w.memory_provider.release.set()
    await running
    for name in ("notes", "threads", "canon", "entities", "relationship", "sessions"):
        assert await table(w, f"SELECT * FROM {name}") == [], name
    state = await w.conv.snapshot()
    assert state["memory"]["notes"] == 0 and state["memory"]["closeness_level"] == "new"
    await w.say("hi")
    assert "first time you two are talking" in w.volatile
    assert await table(w, "SELECT COUNT(*) FROM spend") != [(0,)]  # totals are kept


# requests made in chat


def test_requests_to_forget_or_drop_a_subject_are_noticed():
    persona = PERSONAS[P]
    for text in (
        "forget that please",
        "pls forget i said that",
        "don't bring up my dad again",
        "stop mentioning her",
        "bhool ja yaar",
        "papa ke baare mein mat bolna",
    ):
        assert analyse_turn(text, [], [], persona).memory_request, text
    for text in ("ugh forget it, never mind", "i forgot my keys", "i want to die forget that"):
        assert not analyse_turn(text, [], [], persona).memory_request, text


async def test_forget_that_is_acknowledged_now_and_applied_at_consolidation(world):
    forget = consolidated(forget={"notes": [1], "threads": [1, 42]})
    w = world(memory_json=[INTERVIEW, forget])
    await remembered(w)

    events = await w.say("forget that i told you about the razorpay interview")
    assert events[0]["type"] == "accepted" and events[0]["memory_request"] is True
    assert "acknowledge it simply" in w.volatile
    assert "On your mind" not in w.volatile  # nothing recalled on this turn
    state = await w.conv.snapshot()
    assert state["memory"]["requests_pending"] == 1
    assert [m["memory_request"] for m in state["messages"]] == ["pending", None]

    await w.later(minutes=31)
    assert "forget:" in w.memory_provider.worker_requests[-1].system
    assert await w.conv.memory.notes(P) == []
    assert await w.conv.memory.threads(P, ("open", "asked", "resolved")) == []
    assert (await w.conv.snapshot())["memory"]["requests_pending"] == 0


async def test_a_forget_request_does_not_override_a_newer_edit(world):
    forget = consolidated(forget={"notes": [1]})
    w = world(memory_json=[INTERVIEW, forget])
    await remembered(w)
    await w.say("forget about the razorpay interview")
    running = await consolidation_in_flight(w)
    await w.conv.controls.edit_note(1, revision=1, gist="Interview at Razorpay, keep this")
    w.memory_provider.release.set()
    await running
    assert [n.gist for n in await w.conv.memory.notes(P)] == ["Interview at Razorpay, keep this"]


# why did this come up, and events


async def test_why_did_this_come_up(world):
    w = world(
        memory_json=[INTERVIEW], replies=["ok", "ok", "wait, how did the Razorpay interview go?"]
    )
    await remembered(w)
    await w.later(days=3)
    await w.say("hey")
    reply_id = (await w.conv.snapshot())["messages"][-1]["id"]

    why = await w.conv.controls.explain(reply_id)
    assert [(i["ref"], i["status"]) for i in why["items"]] == [("thread:1", "present")]
    assert why["items"][0]["thread"]["summary"] == "Razorpay interview"
    await w.store.run(lambda c: c.execute("DELETE FROM threads"))
    gone = (await w.conv.controls.explain(reply_id))["items"][0]
    assert gone == {"ref": "thread:1", "type": "thread", "status": "forgotten"}
    with pytest.raises(TurnRejected):
        await w.conv.controls.explain(9999)


async def test_app_events_announce_memory_work(world):
    w = world(memory_json=[INTERVIEW])
    async with w.conv.events.subscribe({"consolidation", "memory_changed"}) as queue:
        await remembered(w)
        await w.conv.controls.delete_note(1)
        got = [queue.get_nowait() for _ in range(queue.qsize())]
    assert got[0] == (
        "consolidation",
        {
            "persona_id": P,
            "session_id": got[0][1]["session_id"],
            "status": "done",
            "added": {"notes": 1, "threads": 1, "canon": 1},
            "forgot": 0,
        },
    )
    assert [g[1]["reason"] for g in got[1:]] == ["consolidated", "deleted"]
    assert got[-1][1]["refs"] == ["note:1"]


async def test_a_consolidation_that_fails_for_good_is_announced(world):
    w = world(memory_json=["bad", "bad", "bad", "bad"])
    async with w.conv.events.subscribe({"consolidation"}) as queue:
        await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
        await w.later(minutes=31)
        await w.later(minutes=5)
        statuses = [queue.get_nowait()[1]["status"] for _ in range(queue.qsize())]
    assert statuses == ["failed"]


# HTTP


def _seed(settings) -> None:
    async def run() -> None:
        store = Store(settings.db_path)
        await store.run(
            lambda c: c.execute(
                "INSERT INTO notes(persona_id, kind, origin, gist, created_at, updated_at) "
                "VALUES (?, 'fact', 'user_said', 'Plays the guitar', ?, ?)",
                (P, "2026-10-19T20:00:00+00:00", "2026-10-19T20:00:00+00:00"),
            )
        )
        store.close()

    asyncio.run(run())


def test_memory_control_endpoints(settings):
    _seed(settings)
    with TestClient(create_app(settings, provider=FakeProvider(chunk_delay=0))) as client:
        note = client.get("/api/memory").json()["notes"][0]
        assert note["revision"] == 1

        stale = client.patch(
            f"/api/memory/notes/{note['id']}", json={"revision": 5, "pinned": True}
        )
        assert stale.status_code == 409 and stale.json()["code"] == "stale_revision"
        pinned = client.patch(
            f"/api/memory/notes/{note['id']}", json={"revision": 1, "pinned": True}
        )
        assert pinned.status_code == 200 and pinned.json()["pinned"]
        assert client.patch("/api/memory/threads/3", json={"revision": 1}).status_code == 422
        assert (
            client.patch("/api/memory/threads/3", json={"revision": 1, "status": "resolved"})
        ).status_code == 404

        boundary = client.post("/api/memory/boundaries", json={"text": "my exams"}).json()
        assert boundary["boundaries"] == ["my exams"]
        assert client.delete("/api/memory/boundaries/0").json()["boundaries"] == []

        assert client.patch("/api/memory/settings", json={"enabled": False}).json() == {
            "persona_id": P,
            "enabled": False,
        }
        assert client.get("/api/state").json()["memory"]["enabled"] is False

        export = client.get("/api/memory/export")
        assert "attachment" in export.headers["content-disposition"]
        assert export.json()["notes"][0]["gist"] == "Plays the guitar"

        assert client.get("/api/messages/12345/memory").status_code == 404

        wrong = client.request("DELETE", f"/api/memory?persona_id={P}", json={"confirm": "x"})
        assert wrong.status_code == 422 and wrong.json()["code"] == "confirmation_required"
        done = client.request("DELETE", f"/api/memory?persona_id={P}", json={"confirm": P})
        assert done.status_code == 200 and done.json()["forgot"]["notes"] == 1
        assert client.get("/api/memory").json()["notes"] == []
        assert client.delete(f"/api/memory/notes/{note['id']}").status_code == 404
