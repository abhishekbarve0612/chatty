from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import BaseModel

from chatty.config import Settings
from chatty.models import Router
from chatty.providers.fake import FakeProvider
from chatty.spending import Spending
from chatty.store import CallFilter, Store
from chatty.structured import StructuredOutputError, call_structured, json_schema


class Verdict(BaseModel):
    passed: bool
    reason: str


class Outer(BaseModel):
    verdicts: list[Verdict]


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


@pytest.fixture
def spending(store):
    return Spending(
        store, tz=ZoneInfo("UTC"), clock=lambda: datetime(2026, 10, 19, tzinfo=UTC), demo=True
    )


def test_schema_is_closed_and_untitled():
    schema = json_schema(Outer)
    assert schema["additionalProperties"] is False
    assert "title" not in schema
    nested = schema["$defs"]["Verdict"]
    assert nested["additionalProperties"] is False
    assert "title" not in nested["properties"]["passed"]


async def test_valid_output_on_the_first_try(spending, store):
    provider = FakeProvider(json_replies=['{"passed": true, "reason": "fine"}'])
    result = await call_structured(
        provider, spending, Verdict, kind="eval_judge", system="s", prompt="p"
    )
    assert result == Verdict(passed=True, reason="fine")
    calls = await store.list_calls(CallFilter(kind="eval_judge"), limit=10)
    assert [c["outcome"] for c in calls] == ["completed"]
    assert provider.worker_requests[0].schema == json_schema(Verdict)


async def test_one_repair_attempt_after_invalid_output(spending, store):
    provider = FakeProvider(
        json_replies=['{"passed": "maybe"}', '{"passed": false, "reason": "x"}']
    )
    result = await call_structured(
        provider, spending, Verdict, kind="eval_judge", system="s", prompt="grade it"
    )
    assert result.passed is False
    repair = provider.worker_requests[1].prompt
    assert repair.startswith("grade it")
    assert "did not match" in repair
    assert "maybe" not in repair  # the model's content is never echoed into logs or prompts
    calls = await store.list_calls(CallFilter(kind="eval_judge"), limit=10)
    assert sorted(c["outcome"] for c in calls) == ["completed", "error"]
    assert any(c["error_code"] == "invalid_output" for c in calls)


async def test_gives_up_after_the_repair_fails(spending):
    provider = FakeProvider(json_replies=["not json", "{}"])
    with pytest.raises(StructuredOutputError):
        await call_structured(
            provider, spending, Verdict, kind="eval_judge", system="s", prompt="p"
        )
    assert len(provider.worker_requests) == 2


def test_roles_share_a_provider_when_the_model_is_the_same(tmp_path):
    settings = Settings(
        provider="anthropic", anthropic_api_key="k", data_dir=tmp_path, _env_file=None
    )
    router = Router(settings)
    assert router.get("speaker") is router.get("memory") is router.get("judge")
    assert router.roles.memory.model == "claude-opus-5-5"


def test_roles_get_their_own_model_when_configured(tmp_path):
    settings = Settings(
        provider="anthropic",
        anthropic_api_key="k",
        model="claude-haiku-5-5",
        memory_model="claude-sonnet-5-5",
        data_dir=tmp_path,
        _env_file=None,
    )
    router = Router(settings)
    assert router.roles.speaker.model == "claude-haiku-5-5"
    assert router.roles.memory.model == "claude-sonnet-5-5"
    assert router.get("judge") is router.get("speaker")
    assert router.get("memory") is not router.get("speaker")


def test_schema_drops_limits_providers_reject_but_pydantic_keeps_them():
    from pydantic import Field

    class Scored(BaseModel):
        score: int = Field(ge=1, le=5)
        note: str = Field(max_length=10)
        title: str = ""  # a field with a keyword's name survives

    schema = json_schema(Scored)
    assert "title" in schema["properties"]
    assert "minimum" not in schema["properties"]["score"]
    assert "maxLength" not in schema["properties"]["note"]
    with pytest.raises(ValueError):
        Scored.model_validate({"score": 9, "note": "x"})
