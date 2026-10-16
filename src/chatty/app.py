"""FastAPI application: JSON endpoints plus a POST-based server-sent-event stream."""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from chatty.config import Settings
from chatty.conversation import Conversation, TurnRejected
from chatty.providers.base import Provider
from chatty.store import Store

log = logging.getLogger(__name__)

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


class TurnBody(BaseModel):
    message: str


class SettingsBody(BaseModel):
    persona_id: str | None = None
    thoughts_display: str | None = None
    cost_display: str | None = None


def build_provider(settings: Settings) -> Provider:
    if settings.provider == "anthropic":
        from chatty.providers.anthropic_provider import AnthropicProvider

        key = settings.anthropic_api_key
        return AnthropicProvider(
            settings.model,
            fallbacks=settings.fallbacks,
            api_key=key.get_secret_value() if key else None,
        )
    from chatty.providers.fake import FakeProvider

    return FakeProvider()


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
        speaker = provider or build_provider(settings)
        conversation = Conversation(settings, store, speaker)
        app.state.conversation = conversation
        app.state.provider = speaker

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
            await conversation.shutdown()
            await speaker.aclose()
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

    @app.get("/api/state")
    async def state(request: Request) -> dict:
        return await conv(request).snapshot()

    @app.patch("/api/settings")
    async def update_settings(body: SettingsBody, request: Request) -> dict:
        await conv(request).update_settings(
            persona_id=body.persona_id,
            thoughts_display=body.thoughts_display,
            cost_display=body.cost_display,
        )
        return await conv(request).snapshot()

    @app.get("/api/spending")
    async def spending(request: Request) -> dict:
        conversation = conv(request)
        snap = await conversation.snapshot()
        return await conversation.spending.report(snap["session_id"], snap["persona_id"])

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
