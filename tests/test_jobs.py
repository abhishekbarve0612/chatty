import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from chatty.app import create_app
from chatty.jobs import JobRunner, PollLater
from chatty.providers.base import ProviderError
from chatty.providers.fake import FakeProvider
from chatty.store import Store


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 19, 20, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3")
    yield s
    s.close()


@pytest.fixture
def clock():
    return Clock()


def runner(store, clock, **kw) -> JobRunner:
    return JobRunner(store, clock=clock, retry_delay=timedelta(minutes=2), **kw)


async def test_runs_a_due_job_once(store, clock):
    seen = []
    jobs = runner(store, clock)

    async def handle(job):
        seen.append(job.session_id)

    jobs.register("consolidation", handle)
    assert await jobs.enqueue("consolidation", "consolidation:s1", session_id="s1")
    assert not await jobs.enqueue("consolidation", "consolidation:s1", session_id="s1")
    assert await jobs.run_due() == 1
    assert await jobs.run_due() == 0
    assert seen == ["s1"]
    assert (await store.get_job("consolidation:s1")).status == "done"


async def test_delayed_jobs_wait_their_turn(store, clock):
    jobs = runner(store, clock)
    jobs.register("gist_fold", lambda job: asyncio.sleep(0))
    await jobs.enqueue("gist_fold", "fold:s1", delay=timedelta(minutes=5))
    assert await jobs.run_due() == 0
    clock.advance(minutes=5)
    assert await jobs.run_due() == 1


async def test_failure_retries_with_backoff_then_gives_up(store, clock):
    calls = 0
    jobs = runner(store, clock, max_attempts=2)

    async def flaky(job):
        nonlocal calls
        calls += 1
        raise ProviderError("rate_limited", "busy", retryable=True)

    jobs.register("consolidation", flaky)
    await jobs.enqueue("consolidation", "c:1")
    await jobs.run_due()
    job = await store.get_job("c:1")
    assert (job.status, job.attempts) == ("pending", 1)

    assert await jobs.run_due() == 0  # backing off
    clock.advance(minutes=2)
    await jobs.run_due()
    job = await store.get_job("c:1")
    assert (job.status, job.attempts) == ("failed", 2)
    assert calls == 2
    failures = (await jobs.diagnostics())["recent_failures"]
    assert failures[0]["error_code"] == "rate_limited"


async def test_non_retryable_provider_errors_fail_at_once(store, clock):
    jobs = runner(store, clock, max_attempts=3)

    async def bad_key(job):
        raise ProviderError("provider_auth", "no key", retryable=False)

    jobs.register("consolidation", bad_key)
    await jobs.enqueue("consolidation", "c:1")
    await jobs.run_due()
    assert (await store.get_job("c:1")).status == "failed"


async def test_poll_later_keeps_the_external_id_without_using_attempts(store, clock):
    polls = []
    jobs = runner(store, clock, max_attempts=1)

    async def batch(job):
        polls.append(job.external_id)
        if job.external_id is None:
            raise PollLater(timedelta(minutes=10), external_id="batch_1")
        if len(polls) < 3:
            raise PollLater(timedelta(minutes=10))

    jobs.register("consolidation", batch)
    await jobs.enqueue("consolidation", "c:1")
    for _ in range(3):
        await jobs.run_due()
        clock.advance(minutes=10)
    job = await store.get_job("c:1")
    assert polls == [None, "batch_1", "batch_1"]
    assert (job.status, job.attempts, job.external_id) == ("done", 1, "batch_1")


async def test_interrupted_jobs_resume_after_a_restart(store, clock):
    jobs = runner(store, clock)
    await jobs.enqueue("consolidation", "c:1")
    job = (await store.due_jobs(["consolidation"], clock()))[0]
    assert await store.claim_job(job, clock())  # then the process dies

    restarted = runner(store, clock, poll_interval=0.01)
    done = asyncio.Event()

    async def handle(job):
        done.set()

    restarted.register("consolidation", handle)
    await restarted.start()
    await asyncio.wait_for(done.wait(), timeout=2)
    await restarted.stop()
    job = await store.get_job("c:1")
    # The interrupted run counts, so a job that crashes the process can't loop forever.
    assert (job.status, job.attempts) == ("done", 2)


def test_diagnostics_endpoint_reports_models_and_jobs(settings):
    with TestClient(create_app(settings, provider=FakeProvider())) as client:
        body = client.get("/api/diagnostics").json()
    assert body["models"] == {
        "speaker": "fake",
        "memory": "fake",
        "judge": "fake",
        "careful": "fake",
    }
    assert body["jobs"] == []
