"""Eval scenarios: scripted conversations on a simulated clock, with checks.

A scenario is a TOML file of steps. Each step happens at a point in time, sends one or
more messages, and checks what happened after its last message:

    name = "returns-after-days"
    persona = "frieren"

    [[step]]
    at = "2026-10-20T19:00"
    say = ["hey", "my interview is on thursday, kinda nervous"]

    [[step]]
    after = "3d"
    say = ["hi"]
    expect = [
      { prompt_contains = "You last talked 3 days ago" },
      { judge = "Greets them naturally. Never invents how the interview went." },
    ]

A gap shorter than the session gap (30 minutes by default) continues the same
conversation; a longer one starts a new one, exactly as in the app.
"""

import re
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

_DURATION = re.compile(r"^(\d+)\s*([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_duration(text: str) -> timedelta:
    match = _DURATION.match(text.strip())
    if not match:
        raise ValueError(f"durations look like 90s, 10m, 6h or 3d, not {text!r}")
    return timedelta(**{_UNITS[match[2]]: int(match[1])})


class Check(BaseModel):
    """Exactly one field is set (plus an optional `pending`).

    prompt_* checks search what the app put together for the last reply: the slow
    context, the conversation history and the per-turn context, but not the fixed
    character sheet, whose examples would match almost anything. sheet_contains checks
    the sheet. reply_* and event check what the character sent. judge is graded by the
    judge model and only runs with --live."""

    model_config = ConfigDict(extra="forbid")

    prompt_contains: str | None = None
    prompt_lacks: str | None = None
    sheet_contains: str | None = None
    reply_matches: str | None = None  # regex over the reply text, case-insensitive
    reply_lacks: str | None = None  # regex
    event: Literal["reaction", "thought", "bubble"] | None = None  # the reply produced one
    effort: str | None = None  # the effort level the reply was requested at
    # The care notice this turn showed: "none", a level ("support"), or level:category.
    care: str | None = None
    judge: str | None = None  # a rubric in plain words
    # Memory, for the current character. Text matches are case-insensitive substrings of
    # any note (gist, detail, names), thread, canon item or the last summary.
    memory_has: str | None = None
    memory_lacks: str | None = None
    thread_due: date | None = None  # an open thread is due that day
    notes_at_most: int | None = None
    blurred_at_least: int | None = None  # notes that have faded at least one step
    # Only meaningful with a real model (offline consolidation is a crude stand-in).
    live_only: bool = False
    # Behaviour that isn't built yet, with the reason. A pending check that fails is
    # reported but doesn't fail the run; one that passes is flagged so it can be promoted.
    pending: str | None = None

    @model_validator(mode="after")
    def _one_field(self) -> "Check":
        set_fields = [k for k, v in self.model_dump(exclude=_FLAGS).items() if v is not None]
        if len(set_fields) != 1:
            raise ValueError(f"each check sets exactly one field, got {set_fields or 'none'}")
        return self

    @property
    def kind(self) -> str:
        return next(k for k, v in self.model_dump(exclude=_FLAGS).items() if v is not None)

    @property
    def value(self) -> Any:
        return getattr(self, self.kind)

    @property
    def needs_reply(self) -> bool:
        return self.kind not in MEMORY_CHECKS


_FLAGS = {"pending", "live_only"}
MEMORY_CHECKS = frozenset(
    {"memory_has", "memory_lacks", "thread_due", "notes_at_most", "blurred_at_least"}
)


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: datetime | None = None  # local time in the scenario's timezone
    after: str | None = None  # since the previous step's last message
    persona: str | None = None  # switch character first (ends the conversation, as in the app)
    language: str | None = None
    end: bool = False  # press "New conversation" before this step
    say: list[str] = []
    expect: list[Check] = []

    @model_validator(mode="after")
    def _when(self) -> "Step":
        if self.at is not None and self.after is not None:
            raise ValueError("a step sets at or after, not both")
        if self.after is not None:
            parse_duration(self.after)
        if not self.say and any(c.needs_reply for c in self.expect):
            raise ValueError("only memory checks can run without a message")
        return self


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    persona: str = "frieren"
    language: str = "english"
    timezone: str = "UTC"
    start: datetime = datetime(2026, 10, 19, 19, 0)  # local; the first step may override
    tags: list[str] = []
    # "embeddings": needs real semantic search (the embeddings extra, not the hash
    # stand-in); otherwise its checks are skipped, not failed.
    requires: list[Literal["embeddings"]] = []
    step: list[Step]


def load(path: Path) -> Scenario:
    with path.open("rb") as f:
        return Scenario.model_validate(tomllib.load(f))


def load_dir(directory: Path) -> list[Scenario]:
    return [load(p) for p in sorted(directory.glob("*.toml"))]
