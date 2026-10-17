"""Phase D: forgetting curve, reconsolidation, gist ladder, closeness, wake, mood."""

from datetime import timedelta

import pytest

from chatty import mood
from chatty.memory import activation, closeness, closeness_level, vividness_of
from chatty.prompt import slow_system
from chatty.recall import _Candidate, _choose
from chatty.rhythm import wake_hint
from test_memory import INTERVIEW, T0, P, consolidated, world  # noqa: F401


def act(days: float, *, salience=0.3, recalls=0, strength=1.0, pinned=False, recalled_days=None):
    return activation(
        created_at=T0,
        last_recalled_at=T0 + timedelta(days=recalled_days) if recalled_days is not None else None,
        recall_count=recalls,
        salience=salience,
        strength=strength,
        pinned=pinned,
        now=T0 + timedelta(days=days),
    )


def test_an_ordinary_memory_blurs_then_fades():
    assert vividness_of(act(1)) == "vivid"
    assert vividness_of(act(10)) == "hazy"
    assert vividness_of(act(20)) == "faint"


def test_what_mattered_lasts_longer_and_recall_stretches_it():
    assert vividness_of(act(10, salience=0.9)) == "vivid"
    assert act(20, salience=0.9) > act(20, salience=0.3)
    # Recalled on day 8: its clock restarts and it fades half as fast.
    assert vividness_of(act(18, recalls=1, recalled_days=8)) == "vivid"
    assert vividness_of(act(18, recalls=0)) == "faint"


def test_pinned_memories_do_not_fade():
    assert act(400, pinned=True) == 1.0


async def test_recall_strengthens_a_memory(world):  # noqa: F811
    w = world(memory_json=[INTERVIEW])
    await w.say("so my interview at razorpay is on thursday", "kinda nervous honestly")
    await w.later(days=12)
    note = (await w.conv.memory.notes(P))[0]
    before = note.activation(w.clock.now)
    await w.conv.memory.mark_recalled([f"note:{note.id}"], w.clock.now)
    after = (await w.conv.memory.notes(P))[0]
    assert after.strength == pytest.approx(1.15)
    assert after.activation(w.clock.now) > before
    assert after.vividness(w.clock.now) == "vivid"


async def test_old_memories_blur_one_step_at_each_consolidation(world):  # noqa: F811
    detailed = consolidated(
        notes=[
            {
                "op": "add",
                "kind": "event",
                "gist": "Had a Razorpay system design round on 2 October 2026",
                "detail": "Was asked about rate limiters and froze for a minute.",
            }
        ]
    )
    w = world(memory_json=[detailed])
    await w.say("had my razorpay system design round today, froze on rate limiters")
    await w.later(days=40)  # long faded

    await w.say("went hiking this weekend with my cousins, legs are dead")
    await w.later(minutes=31)
    fade_prompt = w.memory_provider.worker_requests[-1].prompt
    assert "Fading memories" in fade_prompt and "- fade 1 (step 1 of 3)" in fade_prompt
    note = next(n for n in await w.conv.memory.notes(P) if n.id == 1)
    assert (
        note.gist_rung == 1 and note.gist != "Had a Razorpay system design round on 2 October 2026"
    )
    assert note.detail  # specifics survive the first step...

    await w.say("my cousins want to go hiking again next month, should be fun")
    await w.later(minutes=31)
    note = next(n for n in await w.conv.memory.notes(P) if n.id == 1)
    assert note.gist_rung == 2 and note.detail == ""  # ...and are gone after the second
    # Blurring doesn't make the memory look new.
    assert note.created_at < T0 + timedelta(hours=1)


async def test_a_fade_for_a_note_that_was_not_offered_is_ignored(world):  # noqa: F811
    fresh = consolidated(
        notes=[{"op": "add", "kind": "fact", "gist": "Owns a cat called Miso"}],
        fade=[{"id": 1, "gist": "Has a pet"}],
    )
    w = world(memory_json=[fresh, consolidated(fade=[{"id": 1, "gist": "Has a pet"}])])
    await w.say("my cat miso knocked my coffee over again")
    await w.later(minutes=31)
    await w.say("miso is asleep on my keyboard now, typical")
    await w.later(minutes=31)
    note = (await w.conv.memory.notes(P))[0]
    assert (note.gist, note.gist_rung) == ("Owns a cat called Miso", 0)  # still fresh


def test_closeness_grows_with_time_together_not_one_long_day():
    one_marathon = closeness(sessions=1, exchanges=200, disclosures=0, days_known=0)
    assert closeness_level(one_marathon) == "new"
    months = closeness(sessions=20, exchanges=300, disclosures=6, days_known=60)
    assert closeness_level(months) == "close"
    assert closeness_level(closeness(sessions=6, exchanges=80, disclosures=2, days_known=14)) == (
        "friendly"
    )


async def test_closeness_is_tracked_per_conversation(world):  # noqa: F811
    w = world(memory_json=[INTERVIEW] * 3)
    for _ in range(3):
        await w.say("so my interview at razorpay is on thursday", "honestly i feel anxious")
        await w.later(days=2)
    rel = await w.conv.memory.relationship(P)
    assert rel.sessions == 3 and rel.disclosures == 3
    assert 0 < rel.closeness < 0.2 and rel.level == "new"
    assert "still getting to know each other" in w.slow


def candidate(ref: str, vividness: str, score: float, *, direct=False) -> _Candidate:
    return _Candidate(ref, score, ref, vividness, [], [], direct)


def test_closeness_gates_unprompted_callbacks():
    pool = [
        candidate("note:1", "vivid", 0.9),
        candidate("note:2", "hazy", 0.8),
        candidate("note:3", "vivid", 0.7),
        candidate("note:4", "hazy", 0.6, direct=True),
        candidate("thread:5", "vivid", 0.5),
    ]
    refs = lambda level: [i.ref for i in _choose(list(pool), level)]  # noqa: E731
    assert refs("new") == ["note:1", "note:4", "thread:5"]
    assert refs("friendly") == ["note:1", "note:4", "thread:5"]
    assert refs("close") == ["note:1", "note:2", "note:4"]


def test_slow_prompt_names_the_closeness():
    text = slow_system(
        sessions=20,
        first_met=T0,
        support_style="unknown",
        nicknames=(),
        boundaries=(),
        canon=[],
        closeness="close",
    )
    assert "You're close" in text


def test_wake_hints():
    assert wake_hint(None, mid_conversation=False) is None
    assert wake_hint(timedelta(days=3), mid_conversation=False) is None
    assert "over a week" in wake_hint(timedelta(days=8), mid_conversation=False)
    assert "over a month" in wake_hint(timedelta(days=40), mid_conversation=False)
    assert wake_hint(timedelta(days=40), mid_conversation=True) is None
    assert "guilt-trip" in wake_hint(timedelta(days=8), mid_conversation=False)


async def test_a_long_gap_gets_a_warm_hello(world):  # noqa: F811
    w = world()
    await w.say("hey, just saying hi")
    await w.later(days=9)
    await w.say("heyyy")
    assert "It's been over a week since you last talked." in w.volatile


def test_mood_drifts_back_to_baseline():
    base = mood.settle(None, "frieren", T0)
    assert mood.describe(base, "frieren") is None
    low = mood.nudge(base, "my grandma is in hospital", delicate=True)
    assert "serious" in mood.describe(low, "frieren")
    later = mood.settle(low, "frieren", T0 + timedelta(hours=12))
    assert mood.describe(later, "frieren") is None
    bright = mood.nudge(base, "I GOT THE JOB 🎉", delicate=False)
    assert "brighter" in mood.describe(bright, "frieren")


async def test_mood_colours_the_conversation_then_fades(world, settings):  # noqa: F811
    w = world()
    await w.say("my grandma is in the hospital and it's not looking good")
    await w.say("anyway, how was your day")
    assert "Your mood right now: a little more serious than usual" in w.volatile
    await w.later(days=1)
    await w.say("hey")
    assert "Your mood right now" not in w.volatile


async def test_mood_can_be_turned_off(world, settings):  # noqa: F811
    w = world()
    w.conv._settings = settings.model_copy(update={"mood": False})
    await w.say("my grandma is in the hospital and it's not looking good")
    await w.say("anyway, how was your day")
    assert "Your mood right now" not in w.volatile
