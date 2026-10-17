from datetime import UTC, datetime, timedelta

from chatty.personas import PERSONAS
from chatty.prompt import BoardItem, VolatileContext, history, stable_system, volatile_system
from chatty.store import MessageRow

NOW = datetime(2026, 10, 15, 21, 40, tzinfo=UTC)


def row(i, role, content):
    return MessageRow(i, "s", role, content, None, False, False, NOW)


def test_stable_prompt_has_no_per_turn_data():
    text = stable_system(PERSONAS["frieren"])
    assert "Frieren" in text and "<pause>" in text and "<split>" in text
    assert "2026" not in text and "Thursday" not in text


def test_volatile_prompt_phrases_memory_by_vividness():
    ctx = VolatileContext(
        now_local=NOW,
        since_last_chat=timedelta(days=3),
        mid_conversation=False,
        board=[
            BoardItem(text="interview on Thursday; outcome unknown", vividness="vivid"),
            BoardItem(text="sister maybe moved to Pune", vividness="hazy"),
            BoardItem(text="once mentioned a pottery class", vividness="faint"),
        ],
        previous_tail=[],
        previous_ended=None,
        hints=("Short message. Keep the reply short too, one bubble is fine.",),
    )
    text = volatile_system(ctx)
    assert "Thursday, 9:40 PM" in text
    assert "3 days ago" in text
    assert "(vivid) interview" in text and "(hazy) sister" in text
    assert "don't bring these up" in text and "pottery" in text
    assert "Short message" in text


def test_history_alternates_starts_with_user_and_respects_budget():
    rows = [
        row(1, "assistant", "hey!"),
        row(2, "user", "x" * 50),
        row(3, "user", "second"),
        row(4, "assistant", ""),
        row(5, "assistant", "ok"),
        row(6, "user", "latest"),
    ]
    msgs = history(rows, budget_chars=10_000)
    assert [m.role for m in msgs] == ["user", "assistant", "user"]
    assert msgs[0].content.endswith("second")
    trimmed = history(rows, budget_chars=10)
    assert [m.content for m in trimmed] == ["latest"]


def test_history_trims_in_steps_so_the_cached_prefix_holds():
    def convo(n: int) -> list:
        return [
            row(i, "user" if i % 2 else "assistant", f"m{i:03d}" + "x" * 96)
            for i in range(1, n + 1)
        ]

    budget = 2_000  # room for 20 messages of 100 chars
    firsts = [history(convo(n), budget)[0].content[:4] for n in range(21, 33)]
    # Without steps the first message would change on every turn; with them it holds
    # for several turns at a time.
    assert len(set(firsts)) <= 3
    for n in range(21, 33):
        assert sum(len(m.content) for m in history(convo(n), budget)) <= budget
    # Under budget nothing is dropped.
    assert history(convo(10), budget)[0].content.startswith("m001")
