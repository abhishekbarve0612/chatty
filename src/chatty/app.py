"""FastAPI application: JSON endpoints plus a POST-based server-sent-event stream."""

import asyncio
import contextlib
import csv
import io
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from chatty import embeddings
from chatty.config import Role, Settings
from chatty.conversation import Conversation, TurnRejected
from chatty.jobs import JobRunner
from chatty.memory import memory_report
from chatty.personas import PERSONAS
from chatty.providers.base import Provider
from chatty.store import CallFilter, Store

log = logging.getLogger(__name__)

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


_CSV_COLUMNS = (
    "id",
    "created_at",
    "kind",
    "kind_label",
    "background",
    "outcome",
    "error_code",
    "model",
    "effort",
    "duration_ms",
    "persona_id",
    "session_id",
    "message_id",
    "status",
    "usd",
    "uncached_usd",
    "input_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "output_tokens",
)


def _aware(value: datetime | None, tz: ZoneInfo) -> datetime | None:
    """Query times without an offset are read in the app's timezone."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=tz)


def _calls_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


class TurnBody(BaseModel):
    message: str


class SettingsBody(BaseModel):
    persona_id: str | None = None
    thoughts_display: str | None = None
    cost_display: str | None = None
    language: str | None = None


def build_provider(settings: Settings, role: Role = "speaker") -> Provider:
    if settings.provider == "anthropic":
        from chatty.providers.anthropic_provider import AnthropicProvider

        key = settings.anthropic_api_key
        return AnthropicProvider(
            settings.model_for(role),
            fallbacks=settings.fallbacks,
            api_key=key.get_secret_value() if key else None,
        )
    from chatty.providers.fake import FakeProvider

    return FakeProvider()


@dataclass(frozen=True)
class ModelRoles:
    """Which provider serves each kind of work. Roles on the same model share one."""

    speaker: Provider
    memory: Provider
    judge: Provider
    careful: Provider

    def distinct(self) -> list[Provider]:
        seen: list[Provider] = []
        for p in (self.speaker, self.memory, self.judge, self.careful):
            if not any(p is s for s in seen):
                seen.append(p)
        return seen


def build_roles(settings: Settings, speaker: Provider | None = None) -> ModelRoles:
    """A provider passed in (tests, embedding) serves every role."""
    if speaker is not None:
        return ModelRoles(speaker, speaker, speaker, speaker)
    by_model: dict[str, Provider] = {}

    def get(role: Role) -> Provider:
        model = settings.model_for(role)
        if model not in by_model:
            by_model[model] = build_provider(settings, role)
        return by_model[model]

    return ModelRoles(get("speaker"), get("memory"), get("judge"), get("careful"))


def attach_memory(
    jobs: JobRunner,
    store: Store,
    conversation: Conversation,
    provider: Provider,
    settings: Settings,
    clock=None,
    vectors=None,
) -> None:
    """Register the background memory work: consolidation and conversation folds."""
    from chatty.consolidation import Consolidator
    from chatty.fold import Folder

    consolidator = Consolidator(
        store,
        conversation.memory,
        provider,
        conversation.spending,
        tz=ZoneInfo(settings.timezone),
        effort=settings.memory_effort,
        clock=clock or (lambda: datetime.now(UTC)),
        vectors=vectors,
    )
    folder = Folder(store, provider, conversation.spending, effort=settings.memory_effort)
    jobs.register("consolidation", consolidator.run)
    jobs.register("gist_fold", folder.run)


def create_app(
    settings: Settings | None = None,
    *,
    provider: Provider | None = None,
    sweep_interval: float = 60.0,
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(settings.db_path)
        roles = build_roles(settings, provider)
        speaker = roles.speaker
        jobs = JobRunner(store, clock=lambda: datetime.now(UTC))
        embedder = embeddings.build(settings.embeddings, settings.data_dir)
        vectors = embeddings.Vectors(store, embedder) if embedder else None
        conversation = Conversation(
            settings, store, speaker, jobs=jobs, careful=roles.careful, vectors=vectors
        )
        attach_memory(jobs, store, conversation, roles.memory, settings, vectors=vectors)
        app.state.conversation = conversation
        app.state.provider = speaker
        app.state.roles = roles
        app.state.jobs = jobs
        await jobs.start()

        async def sweeper() -> None:
            while True:
                try:
                    await conversation.sweep()
                except Exception:
                    log.exception("sweep failed")
                await asyncio.sleep(sweep_interval)

        task = asyncio.create_task(sweeper())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await jobs.stop()
            await conversation.shutdown()
            for p in roles.distinct():
                await p.aclose()
            store.close()

    app = FastAPI(title="Chatty", lifespan=lifespan)

    @app.exception_handler(TurnRejected)
    async def rejected(_: Request, exc: TurnRejected) -> JSONResponse:
        return JSONResponse(
            {"code": exc.code, "message": exc.message, "retryable": False},
            status_code=exc.status,
        )

    def conv(request: Request) -> Conversation:
        return request.app.state.conversation

    @app.get("/api/health")
    async def health(request: Request) -> dict:
        speaker = request.app.state.provider
        return {
            "ok": True,
            "provider": speaker.name,
            "model": getattr(speaker, "model", None),
        }

    @app.get("/api/diagnostics")
    async def diagnostics(request: Request) -> dict:
        """Local metadata for debugging background work. Never contains message text."""
        roles: ModelRoles = request.app.state.roles
        timings = sorted(conv(request).recall.timings_ms)

        def pct(q: float) -> float | None:
            return (
                round(timings[min(int(q * len(timings)), len(timings) - 1)], 2) if timings else None
            )

        return {
            "models": {
                "speaker": roles.speaker.model,
                "memory": roles.memory.model,
                "judge": roles.judge.model,
                "careful": roles.careful.model,
            },
            "recall": {"samples": len(timings), "p50_ms": pct(0.5), "p95_ms": pct(0.95)},
            "late_recall": (
                {
                    "model": deep._vectors.embedder.name,
                    "searches": deep.searched,
                    "surfaced": deep.fired,
                    "last_ms": round(deep.last_ms, 1) if deep.last_ms is not None else None,
                }
                if (deep := conv(request).deep)
                else None
            ),
            **await request.app.state.jobs.diagnostics(),
        }

    @app.get("/api/memory")
    async def memory(
        request: Request,
        persona_id: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        before_id: int | None = None,
    ) -> dict:
        """What a character remembers, for reading. Defaults to the current character."""
        conversation = conv(request)
        persona_id = persona_id or (await conversation.persona()).id
        if persona_id not in PERSONAS:
            raise TurnRejected("unknown_persona", "No character with that id.", 422)
        return await memory_report(conversation.memory, persona_id, limit, before_id)

    @app.get("/api/state")
    async def state(request: Request) -> dict:
        return await conv(request).snapshot()

    @app.patch("/api/settings")
    async def update_settings(body: SettingsBody, request: Request) -> dict:
        await conv(request).update_settings(
            persona_id=body.persona_id,
            thoughts_display=body.thoughts_display,
            cost_display=body.cost_display,
            language=body.language,
        )
        return await conv(request).snapshot()

    @app.get("/api/spending")
    async def spending(request: Request) -> dict:
        conversation = conv(request)
        snap = await conversation.snapshot()
        return await conversation.spending.report(snap["session_id"], snap["persona_id"])

    def usage_filter(
        kind: str | None,
        background: bool | None,
        outcome: str | None,
        model: str | None,
        persona_id: str | None,
        session_id: str | None,
        since: datetime | None,
        until: datetime | None,
    ) -> CallFilter:
        tz = ZoneInfo(settings.timezone)
        return CallFilter(
            kind=kind,
            background=background,
            outcome=outcome,
            model=model,
            persona_id=persona_id,
            session_id=session_id,
            since=_aware(since, tz),
            until=_aware(until, tz),
        )

    @app.get("/api/usage/summary")
    async def usage_summary(
        request: Request,
        since: datetime | None = None,
        until: datetime | None = None,
        days: int = Query(30, ge=1, le=366),
    ) -> dict:
        tz = ZoneInfo(settings.timezone)
        return await conv(request).spending.summary(
            since=_aware(since, tz), until=_aware(until, tz), days=days
        )

    @app.get("/api/usage/calls")
    async def usage_calls(
        request: Request,
        limit: int = Query(50, ge=1, le=500),
        before_id: int | None = None,
        kind: str | None = None,
        background: bool | None = None,
        outcome: str | None = None,
        model: str | None = None,
        persona_id: str | None = None,
        session_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> dict:
        filters = usage_filter(
            kind, background, outcome, model, persona_id, session_id, since, until
        )
        return await conv(request).spending.calls(filters, limit=limit, before_id=before_id)

    @app.get("/api/usage/calls.csv")
    async def usage_calls_csv(
        request: Request,
        kind: str | None = None,
        background: bool | None = None,
        outcome: str | None = None,
        model: str | None = None,
        persona_id: str | None = None,
        session_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> Response:
        filters = usage_filter(
            kind, background, outcome, model, persona_id, session_id, since, until
        )
        spending = conv(request).spending
        rows: list[dict] = []
        before: int | None = None
        while True:
            page = await spending.calls(filters, limit=500, before_id=before)
            rows += page["items"]
            before = page["next_before_id"]
            if before is None:
                break
        return Response(
            _calls_csv(rows),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="chatty-llm-calls.csv"'},
        )

    @app.get("/api/usage/calls/{call_id}")
    async def usage_call(call_id: int, request: Request) -> dict:
        call = await conv(request).spending.call(call_id)
        if call is None:
            raise TurnRejected("not_found", "No call with that id.", 404)
        return call

    @app.get("/api/usage/stream")
    async def usage_stream(request: Request) -> StreamingResponse:
        spending = conv(request).spending

        async def events() -> AsyncIterator[str]:
            async with spending.subscribe() as queue:
                yield f"event: overall\ndata: {json.dumps(await spending.overall())}\n\n"
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    yield f"event: call\ndata: {json.dumps(event)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/care/{notice_id}/dismiss")
    async def dismiss_care(notice_id: int, request: Request) -> dict:
        notice = await conv(request).dismiss_care(notice_id)
        if notice is None:
            raise TurnRejected("not_found", "No such notice.", 404)
        return notice

    @app.post("/api/conversation/end")
    async def end_conversation(request: Request) -> dict:
        await conv(request).end_conversation()
        return await conv(request).snapshot()

    @app.post("/api/turns")
    async def start_turn(body: TurnBody, request: Request) -> StreamingResponse:
        conversation = conv(request)
        turn = await conversation.start_turn(body.message)

        async def events() -> AsyncIterator[str]:
            try:
                async for event in turn.stream():
                    yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
            finally:
                # Covers client disconnects: a reply nobody is reading stops.
                if not turn.finished:
                    await conversation.stop(turn.id)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/turns/{turn_id}/stop")
    async def stop_turn(turn_id: str, request: Request) -> dict:
        return {"stopped": await conv(request).stop(turn_id)}

    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app
