"""Background work that never blocks a reply: consolidation, summaries, batch polling.

Jobs live in SQLite, so a restart resumes them. Each job has a unique key (for example
"consolidation:<session id>"), which makes enqueueing idempotent. The runner works one job
at a time, so background calls never compete with each other for provider capacity.

A handler finishes normally (done), raises PollLater to be looked at again later (for
work submitted to a batch API), or raises to fail. Failures are retried with backoff up
to max_attempts; a provider error marked not retryable fails at once. Rows hold only
ids, statuses and error codes, never conversation text.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from chatty.providers.base import ProviderError
from chatty.store import JobRow, Store

log = logging.getLogger(__name__)

Handler = Callable[[JobRow], Awaitable[None]]


class PollLater(Exception):
    """The job was handed to an external system; check back after `delay`."""

    def __init__(
        self, delay: timedelta, external_id: str | None = None, payload: str | None = None
    ) -> None:
        super().__init__("poll later")
        self.delay = delay
        self.external_id = external_id
        self.payload = payload


class JobRunner:
    def __init__(
        self,
        store: Store,
        *,
        clock: Callable[[], datetime],
        max_attempts: int = 2,
        retry_delay: timedelta = timedelta(minutes=2),
        poll_interval: float = 30.0,
    ) -> None:
        self._store = store
        self._clock = clock
        self._max_attempts = max_attempts
        self._retry_delay = retry_delay
        self._poll_interval = poll_interval
        self._handlers: dict[str, Handler] = {}
        self._on_failure: dict[str, Handler] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def register(self, kind: str, handler: Handler, *, on_failure: Handler | None = None) -> None:
        """on_failure runs once when a job of this kind fails for good."""
        self._handlers[kind] = handler
        if on_failure is not None:
            self._on_failure[kind] = on_failure

    async def enqueue(
        self,
        kind: str,
        key: str,
        *,
        session_id: str | None = None,
        persona_id: str | None = None,
        delay: timedelta = timedelta(0),
    ) -> bool:
        now = self._clock()
        added = await self._store.enqueue_job(
            kind,
            key,
            now,
            run_after=now + delay,
            session_id=session_id,
            persona_id=persona_id,
        )
        if added:
            self._wake.set()
        return added

    async def run_due(self) -> int:
        """Run every job that is due now, one at a time. Returns how many ran."""
        ran = 0
        for job in await self._store.due_jobs(list(self._handlers), self._clock()):
            if not await self._store.claim_job(job, self._clock()):
                continue  # someone else took it
            await self._run_one(job)
            ran += 1
        return ran

    async def _run_one(self, job: JobRow) -> None:
        attempts = job.attempts + (1 if job.status == "pending" else 0)
        try:
            await self._handlers[job.kind](job)
        except PollLater as later:
            await self._store.set_job(
                job.id,
                "submitted",
                self._clock(),
                run_after=self._clock() + later.delay,
                external_id=later.external_id,
                payload=later.payload,
            )
        except asyncio.CancelledError:
            # Shutting down: leave it 'running' so the next start requeues it.
            raise
        except Exception as exc:
            code = getattr(exc, "code", None) or type(exc).__name__
            final = attempts >= self._max_attempts or (
                isinstance(exc, ProviderError) and not exc.retryable
            )
            if final:
                log.warning("job %s (%s) failed: %s", job.id, job.kind, code)
                await self._store.set_job(job.id, "failed", self._clock(), error_code=code)
                if (notify := self._on_failure.get(job.kind)) is not None:
                    try:
                        await notify(job)
                    except Exception:
                        log.exception("job failure hook failed")
            else:
                log.info("job %s (%s) will retry: %s", job.id, job.kind, code)
                await self._store.set_job(
                    job.id,
                    "pending",
                    self._clock(),
                    run_after=self._clock() + self._retry_delay * attempts,
                    error_code=code,
                )
        else:
            await self._store.set_job(job.id, "done", self._clock())

    async def start(self) -> None:
        requeued = await self._store.requeue_interrupted_jobs(self._clock())
        if requeued:
            log.info("resuming %d interrupted job(s)", requeued)
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.run_due()
            except Exception:
                log.exception("background jobs failed to run")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)

    async def diagnostics(self) -> dict:
        """Counts and recent error codes. Metadata only."""
        return {
            "jobs": await self._store.job_counts(),
            "recent_failures": await self._store.recent_job_failures(),
        }
