from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from chatty.config import Settings
from chatty.evals.__main__ import DEFAULT_DIR, main
from chatty.evals.runner import Reply, run_scenario
from chatty.evals.scenario import Check, Scenario, load_dir, parse_duration
from chatty.providers.fake import FakeProvider


@pytest.fixture
def base():
    return Settings(provider="fake", _env_file=None)


def scenario(**kw) -> Scenario:
    return Scenario.model_validate({"name": "t", **kw})


def test_durations():
    assert parse_duration("3d") == timedelta(days=3)
    assert parse_duration("90s") == timedelta(seconds=90)
    with pytest.raises(ValueError):
        parse_duration("3 days")


def test_a_check_sets_exactly_one_thing():
    with pytest.raises(ValidationError):
        Check(prompt_contains="a", reply_matches="b")
    with pytest.raises(ValidationError):
        Check(pending="later")
    assert Check(judge="kind", pending="later").kind == "judge"


def test_steps_reject_ambiguous_timing_and_checks_without_messages():
    with pytest.raises(ValidationError):
        scenario(step=[{"at": "2026-10-19T10:00", "after": "1h", "say": ["hi"]}])
    with pytest.raises(ValidationError):
        scenario(step=[{"expect": [{"prompt_contains": "x"}]}])


def test_reply_is_rebuilt_from_stream_events():
    reply = Reply.from_events(
        [
            {"type": "thought_delta", "text": "(careful)"},
            {"type": "bubble_start"},
            {"type": "text_delta", "text": "oh no "},
            {"type": "bubble_start"},
            {"type": "text_delta", "text": "i'm here"},
            {"type": "reaction", "emoji": "🫂"},
        ]
    )
    assert reply.text == "oh no / i'm here"
    assert reply.describe() == "(aside: (careful)) / [reacts 🫂] / oh no / i'm here"


def test_bundled_scenarios_load():
    names = [s.name for s in load_dir(DEFAULT_DIR)]
    assert len(names) >= 6
    assert len(names) == len(set(names))


async def test_bundled_scenarios_pass_offline():
    assert await main(["--dir", str(DEFAULT_DIR), "--embeddings", "hash"]) == 0


async def test_time_gaps_follow_the_app_rules(base):
    sc = scenario(
        step=[
            {"at": "2026-10-19T20:00", "say": ["hello there"]},
            {
                "after": "10m",
                "say": ["still here"],
                "expect": [{"prompt_contains": "middle of a conversation"}],
            },
            {
                "after": "2d",
                "say": ["hey"],
                "expect": [{"prompt_contains": "You last talked 2 days ago."}],
            },
        ]
    )
    result = await run_scenario(sc, speaker=FakeProvider(chunk_delay=0), judge=None, base=base)
    assert [c.status for c in result.checks] == ["pass", "pass"], result.checks


async def test_pending_checks_report_without_failing(base):
    sc = scenario(
        step=[
            {
                "say": ["hi"],
                "expect": [
                    {"prompt_contains": "not there yet", "pending": "future phase"},
                    {"prompt_contains": "first time", "pending": "already works"},
                ],
            }
        ]
    )
    result = await run_scenario(sc, speaker=FakeProvider(chunk_delay=0), judge=None, base=base)
    assert [c.status for c in result.checks] == ["pending", "promote"]
    assert result.passed


async def test_judge_checks_use_the_judge_model(base):
    judge = FakeProvider(
        json_replies=['{"passed": false, "score": 2, "reason": "asks two questions"}']
    )
    sc = scenario(step=[{"say": ["ok gn"], "expect": [{"judge": "No question."}]}])
    result = await run_scenario(sc, speaker=FakeProvider(chunk_delay=0), judge=judge, base=base)
    assert result.checks[0].status == "fail"
    assert result.checks[0].detail == "2/5 asks two questions"
    prompt = judge.worker_requests[0].prompt
    assert "Rubric: No question." in prompt and "them: ok gn" in prompt
    assert "Time of the reply: Monday 19 October 2026, 7:00 PM" in prompt
    assert not result.passed


async def test_judge_checks_skip_offline(base):
    sc = scenario(step=[{"say": ["hi"], "expect": [{"judge": "Friendly."}]}])
    result = await run_scenario(sc, speaker=FakeProvider(chunk_delay=0), judge=None, base=base)
    assert result.checks[0].status == "skip"
    assert result.passed


def test_scenarios_dir_is_in_the_repo():
    assert DEFAULT_DIR == Path(__file__).resolve().parents[1] / "evals" / "scenarios"


async def test_the_judge_is_told_when_time_passed(base):
    judge = FakeProvider(json_replies=['{"passed": true, "score": 5, "reason": "ok"}'])
    sc = scenario(
        step=[
            {"at": "2026-10-19T21:00", "say": ["interview on thursday"]},
            {"after": "3d", "say": ["heyy"], "expect": [{"judge": "Asks about it."}]},
        ]
    )
    result = await run_scenario(sc, speaker=FakeProvider(chunk_delay=0), judge=judge, base=base)
    assert ("—", "— 3 days later · Thursday 22 October, 9:00 PM —") in result.transcript
    prompt = judge.worker_requests[0].prompt
    assert "— Monday 19 October, 9:00 PM —" in prompt
    assert "— 3 days later · Thursday 22 October, 9:00 PM —" in prompt
