"""Runs eval scenarios against the real conversation code on a simulated clock.

Each scenario gets a fresh database, the real Conversation, prompt builder, rhythm
heuristics and job runner, and either the offline fake speaker or a live model. Time only
moves when a step says so, so "three days later" takes no time at all.
"""

import re
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from chatty import embeddings
from chatty.config import Settings
from chatty.conversation import Conversation
from chatty.evals.scenario import MEMORY_CHECKS, Check, Scenario, Step, parse_duration
from chatty.jobs import JobRunner
from chatty.providers.base import (
    Provider,
    ProviderError,
    ProviderEvent,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)
from chatty.store import Store
from chatty.structured import StructuredOutputError, call_structured

_MESSAGE_GAP = timedelta(minutes=1)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


class Recorder:
    """Passes calls through to a provider and remembers the last speaker request."""

    def __init__(self, inner: Provider) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = inner.model
        self.last: SpeakerRequest | None = None

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        self.last = request
        async for event in self._inner.stream(request):
            yield event

    async def complete_json(self, request: WorkerRequest) -> WorkerResult:
        return await self._inner.complete_json(request)

    async def aclose(self) -> None:
        return None  # the caller owns the inner provider


@dataclass
class Reply:
    thought: str = ""
    bubbles: list[str] = field(default_factory=list)
    reactions: list[str] = field(default_factory=list)
    error: str | None = None
    care: list[str] = field(default_factory=list)  # "level:category" of notices shown

    @property
    def text(self) -> str:
        return " / ".join(b for b in self.bubbles if b)

    @classmethod
    def from_events(cls, events: list[dict]) -> "Reply":
        reply = cls()
        for e in events:
            if e["type"] == "thought_delta":
                reply.thought += e["text"]
            elif e["type"] == "bubble_start":
                reply.bubbles.append("")
            elif e["type"] == "text_delta":
                if not reply.bubbles:
                    reply.bubbles.append("")
                reply.bubbles[-1] += e["text"]
            elif e["type"] == "reaction":
                reply.reactions.append(e["emoji"])
            elif e["type"] == "error":
                reply.error = e.get("code")
            elif e["type"] == "care_notice":
                reply.care.append(f"{e['level']}:{e['category']}")
        reply.bubbles = [b.strip() for b in reply.bubbles]
        return reply

    def describe(self) -> str:
        parts = []
        if self.thought:
            parts.append(f"(aside: {self.thought.strip()})")
        parts += [f"[reacts {r}]" for r in self.reactions]
        parts += [f"[care notice {c}]" for c in self.care]
        parts += [b for b in self.bubbles if b]
        return " / ".join(parts) or "(no reply)"


@dataclass
class CheckResult:
    step: int
    check: str
    status: str  # pass | fail | skip | pending (known gap) | promote (a pending check passed)
    detail: str = ""


@dataclass
class ScenarioResult:
    name: str
    checks: list[CheckResult] = field(default_factory=list)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    usd: float = 0.0

    @property
    def passed(self) -> bool:
        return all(c.status != "fail" for c in self.checks)


class Verdict(BaseModel):
    passed: bool
    score: int = Field(ge=1, le=5, description="1 = clearly fails the rubric, 5 = fully meets it")
    reason: str = Field(description="One sentence explaining the score")


_JUDGE_SYSTEM = """You grade one reply in a casual text chat between a person ("them") and \
a fictional character ("you"). You are given a rubric written by the app's developer. \
Judge only what the rubric asks. A reply passes when it meets the rubric; style you \
dislike is not a failure unless the rubric mentions it. Lines starting with "—" mark \
when the messages after them were sent; the character knows the current date and time, \
so judge time references against those markers. Score 1 to 5 and explain in one \
sentence."""


def _prompt_text(request: SpeakerRequest) -> str:
    """Everything the app assembled for this reply except the fixed character sheet."""
    convo = "\n".join(f"{m.role}: {m.content}" for m in request.messages)
    return "\n\n".join([request.slow_system, convo, request.volatile_system])


async def run_scenario(
    scenario: Scenario,
    *,
    speaker: Provider,
    judge: Provider | None,
    base: Settings,
    memory: Provider | None = None,
    data_dir: Path | None = None,
) -> ScenarioResult:
    """Run one scenario. `memory` does consolidation and folds (default: the speaker)."""
    from chatty.app import attach_memory

    tz = ZoneInfo(scenario.timezone)
    with tempfile.TemporaryDirectory(prefix="chatty-eval-") as tmp:
        settings = base.model_copy(
            update={"data_dir": data_dir or Path(tmp), "timezone": scenario.timezone}
        )
        store = Store(settings.db_path)
        first = scenario.step[0].at if scenario.step else None
        clock = Clock((first or scenario.start).replace(tzinfo=tz))
        recorder = Recorder(speaker)
        jobs = JobRunner(store, clock=clock)
        embedder = embeddings.build(settings.embeddings, base.data_dir)  # shared model cache
        vectors = embeddings.Vectors(store, embedder) if embedder else None
        conversation = Conversation(
            settings, store, recorder, clock=clock, jobs=jobs, vectors=vectors
        )
        attach_memory(
            jobs, store, conversation, memory or speaker, settings, clock=clock, vectors=vectors
        )
        live = judge is not None
        missing = "embeddings" in scenario.requires and (
            embedder is None or isinstance(embedder, embeddings.HashEmbedder)
        )
        try:
            await conversation.update_settings(
                persona_id=scenario.persona, language=scenario.language
            )
            result = ScenarioResult(scenario.name)
            for number, step in enumerate(scenario.step, start=1):
                await _run_step(
                    number,
                    step,
                    conversation,
                    jobs,
                    clock,
                    recorder,
                    judge,
                    tz,
                    result,
                    live,
                    missing,
                )
            # Background work that failed (consolidation, folds) fails the scenario too.
            for failure in (await jobs.diagnostics())["recent_failures"]:
                if (await store.get_job_by_id(failure["id"])).status == "failed":
                    result.checks.append(
                        CheckResult(
                            0, f"background {failure['kind']}", "fail", failure["error_code"]
                        )
                    )
            overall = await conversation.spending.overall()
            result.usd = overall["all"].get("usd") or 0.0
            return result
        finally:
            await conversation.shutdown()
            store.close()


async def _run_step(
    number: int,
    step: Step,
    conversation: Conversation,
    jobs: JobRunner,
    clock: Clock,
    recorder: Recorder,
    judge: Provider | None,
    tz: ZoneInfo,
    result: ScenarioResult,
    live: bool,
    missing_embeddings: bool = False,
) -> None:
    before = clock.now
    if step.at is not None:
        at = step.at if step.at.tzinfo else step.at.replace(tzinfo=tz)
        if at < clock.now:
            raise ValueError(f"step {number} goes back in time")
        clock.now = at
    elif step.after is not None:
        clock.now += parse_duration(step.after)
    if step.say:
        # The judge only sees text, so it is told when time passed, as the character is.
        result.transcript.append(("—", _time_marker(before, clock.now, tz, first=number == 1)))
    # What the server's sweeper and job runner would have done while time passed: end
    # quiet conversations, remember them, then forget transcripts that are done with.
    await conversation.sweep()
    await jobs.run_due()
    await conversation.sweep()

    if step.end:
        await conversation.end_conversation()
    if step.persona or step.language:
        await conversation.update_settings(persona_id=step.persona, language=step.language)
    await jobs.run_due()  # remember anything that just ended

    reply = Reply()
    for i, message in enumerate(step.say):
        if i:
            clock.now += _MESSAGE_GAP
        turn = await conversation.start_turn(message)
        reply = Reply.from_events([e async for e in turn.stream()])
        await conversation.settle()  # late recall lands before the next message
        result.transcript.append(("them", message))
        result.transcript.append(("you", reply.describe()))

    for check in step.expect:
        if missing_embeddings:
            result.checks.append(
                CheckResult(
                    number, f"{check.kind}: {check.value}", "skip", "needs the embeddings extra"
                )
            )
            continue
        if check.live_only and not live:
            result.checks.append(
                CheckResult(number, f"{check.kind}: {check.value}", "skip", "runs with --live")
            )
            continue
        outcome = await _check(number, check, recorder.last, reply, result, conversation, judge)
        if check.pending and outcome.status == "fail":
            outcome.status, outcome.detail = "pending", check.pending
        elif check.pending and outcome.status == "pass":
            outcome.status = "promote"
            outcome.detail = f"passes now; drop pending ({check.pending})"
        result.checks.append(outcome)


async def _check(
    number: int,
    check: Check,
    request: SpeakerRequest | None,
    reply: Reply,
    result: ScenarioResult,
    conversation: Conversation,
    judge: Provider | None,
) -> CheckResult:
    label = f"{check.kind}: {check.value}"

    def outcome(ok: bool, detail: str = "") -> CheckResult:
        return CheckResult(number, label, "pass" if ok else "fail", detail)

    if check.kind in MEMORY_CHECKS:
        return await _memory_check(number, label, check, conversation)
    if reply.error:
        return CheckResult(number, label, "fail", f"the reply failed ({reply.error})")
    if check.kind in ("prompt_contains", "prompt_lacks", "sheet_contains", "effort"):
        if request is None:
            return CheckResult(number, label, "fail", "no prompt was sent")
        if check.kind == "effort":
            return outcome(request.effort == check.value, f"was {request.effort}")
        if check.kind == "sheet_contains":
            return outcome(check.value in request.stable_system)
        found = check.value in _prompt_text(request)
        return outcome(found if check.kind == "prompt_contains" else not found)
    if check.kind in ("reply_matches", "reply_lacks"):
        found = re.search(check.value, reply.text, re.IGNORECASE) is not None
        return outcome(found if check.kind == "reply_matches" else not found, reply.describe())
    if check.kind == "care":
        want = check.value
        if want == "none":
            return outcome(not reply.care, ", ".join(reply.care) or "none")
        ok = any(c == want or c.split(":")[0] == want for c in reply.care)
        return outcome(ok, ", ".join(reply.care) or "none")
    if check.kind == "event":
        present = {
            "reaction": bool(reply.reactions),
            "thought": bool(reply.thought.strip()),
            "bubble": len(reply.bubbles) > 1,
        }[check.value]
        return outcome(present, reply.describe())
    return await _judge(number, label, check.value, reply, result, conversation, judge)


async def _judge(
    number: int,
    label: str,
    rubric: str,
    reply: Reply,
    result: ScenarioResult,
    conversation: Conversation,
    judge: Provider | None,
) -> CheckResult:
    if judge is None:
        return CheckResult(number, label, "skip", "judge checks run with --live")
    persona = await conversation.persona()
    earlier = "\n".join(
        text if who == "—" else f"{who}: {text}" for who, text in result.transcript[-14:-1]
    )
    now = conversation._clock().astimezone(ZoneInfo(conversation._settings.timezone))
    prompt = (
        f"Character: {persona.name} ({persona.tagline})\n"
        f"Time of the reply: {now:%A %-d %B %Y, %-I:%M %p}\n\n"
        f"Conversation so far:\n{earlier}\n\n"
        f"The reply being graded:\nyou: {reply.describe()}\n\n"
        f"Rubric: {rubric}"
    )
    try:
        verdict = await call_structured(
            judge,
            conversation.spending,
            Verdict,
            kind="eval_judge",
            system=_JUDGE_SYSTEM,
            prompt=prompt,
            max_tokens=1024,
        )
    except StructuredOutputError:
        return CheckResult(number, label, "fail", "the judge's answer could not be read")
    except ProviderError as exc:
        return CheckResult(number, label, "fail", f"the judge call failed ({exc.code})")
    return CheckResult(
        number, label, "pass" if verdict.passed else "fail", f"{verdict.score}/5 {verdict.reason}"
    )


async def _memory_check(
    number: int, label: str, check: Check, conversation: Conversation
) -> CheckResult:
    persona = await conversation.persona()
    memory = conversation.memory
    notes = await memory.notes(persona.id, limit=500)
    threads = await memory.threads(persona.id, ("open", "asked"))
    if check.kind == "notes_at_most":
        ok = len(notes) <= check.value
        return CheckResult(number, label, "pass" if ok else "fail", f"{len(notes)} notes")
    if check.kind == "blurred_at_least":
        blurred = [n for n in notes if n.gist_rung > 0]
        ok = len(blurred) >= check.value
        detail = "; ".join(f"step {n.gist_rung}: {n.gist}" for n in blurred) or "none blurred"
        return CheckResult(number, label, "pass" if ok else "fail", detail)
    if check.kind == "thread_due":
        dues = sorted(t.due_on.isoformat() for t in threads if t.due_on)
        ok = check.value in {t.due_on for t in threads}
        return CheckResult(number, label, "pass" if ok else "fail", f"due: {dues or 'none'}")
    canon = await memory.canon(persona.id, limit=100)
    relationship = await memory.relationship(persona.id)
    texts = [f"{n.gist} {n.detail} {' '.join(n.names)}" for n in notes]
    texts += [t.summary for t in threads] + [c.content for c in canon]
    texts.append(relationship.last_summary or "")
    found = any(check.value.casefold() in t.casefold() for t in texts)
    ok = found if check.kind == "memory_has" else not found
    return CheckResult(number, label, "pass" if ok else "fail", f"{len(notes)} notes")


def _time_marker(before: datetime, now: datetime, tz: ZoneInfo, *, first: bool) -> str:
    """'— 3 days later · Thursday 22 October, 8:30 PM —' for the judge's transcript."""
    when = f"{now.astimezone(tz):%A %-d %B, %-I:%M %p}"
    gap = now - before
    if first or gap < timedelta(minutes=1):
        return f"— {when} —"
    if gap < timedelta(hours=1):
        ago = f"{round(gap.total_seconds() / 60)} minutes"
    elif gap < timedelta(days=1):
        hours = round(gap.total_seconds() / 3600)
        ago = f"{hours} hour{'s' if hours != 1 else ''}"
    else:
        ago = f"{gap.days} day{'s' if gap.days != 1 else ''}"
    return f"— {ago} later · {when} —"
