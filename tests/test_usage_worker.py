import asyncio
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select

from code_mode_gateway.persistence.database import Database
from code_mode_gateway.persistence.models import DailyUsage
from code_mode_gateway.usage import redis_buffer
from code_mode_gateway.usage import worker as usage_worker
from code_mode_gateway.usage.events import UsageAdmission, UsageEvent, UsageOutcome
from code_mode_gateway.usage.redis_buffer import (
    INITIAL_ID,
    RedisGeneration,
    RedisUsageBuffer,
    UsageUnavailable,
    redis_url_from_env,
)
from code_mode_gateway.usage.store import UsageCursor, UsageCursorChangedError, load_cursor
from code_mode_gateway.usage.worker import WorkerMetrics, ingest_batch, read_batch, reconcile


@pytest.fixture
async def usage_redis(monkeypatch):
    url = os.getenv("CODEMODE_TEST_REDIS_URL")
    if not url:
        pytest.skip("CODEMODE_TEST_REDIS_URL is required for Redis integration tests.")
    prefix = f"codemode:test:{{usage-{uuid4().hex}}}:"
    monkeypatch.setattr(redis_buffer, "_GENERATION_KEY", f"{prefix}generation")
    monkeypatch.setattr(redis_buffer, "_CHECKPOINT_KEY", f"{prefix}checkpoint")
    monkeypatch.setattr(redis_buffer, "_STREAM_PREFIX", f"{prefix}stream:")
    monkeypatch.setattr(redis_buffer, "_EMPTY_STREAM_KEY", f"{prefix}stream:empty")
    buffer = RedisUsageBuffer(url, socket_timeout=2)
    async with Redis.from_url(url, decode_responses=True) as redis:
        try:
            yield buffer, redis, prefix
        finally:
            await buffer.close()
            keys = [key async for key in redis.scan_iter(match=f"{prefix}*")]
            if keys:
                await redis.unlink(*keys)


@pytest.fixture
async def usage_databases():
    worker_url = os.getenv("CODEMODE_TEST_WORKER_DATABASE_URL")
    portal_url = os.getenv("CODEMODE_TEST_DATABASE_URL")
    if not worker_url or not portal_url:
        pytest.skip("PostgreSQL worker and portal test roles are required.")
    worker = Database(worker_url)
    portal = Database(portal_url)
    try:
        yield worker, portal
    finally:
        await worker.close()
        await portal.close()


@pytest.mark.parametrize(
    "fields",
    [
        {"admitted_at": "2026-12-05T00:00:00"},
        {"duration_ms": "-4"},
        {"duration_ms": "3", "outcome": "admitted"},
        {"outcome": "unbounded_custom_outcome"},
    ],
)
def test_usage_wire_rejects_malformed_events(fields):
    admission = UsageAdmission(uuid4(), uuid4(), datetime.now(UTC), uuid4())
    event = UsageEvent(admission, UsageOutcome.OK, 12)
    assert UsageEvent.from_fields(event.fields(), admission.generation) == event
    with pytest.raises(ValueError, match=r"offset-aware|invalid duration|is not a valid"):
        UsageEvent.from_fields(event.fields() | fields, admission.generation)


def test_redis_url_prefers_mounted_configuration(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEMODE_USAGE_REDIS_URL_FILE", raising=False)
    monkeypatch.delenv("CODEMODE_USAGE_REDIS_URL", raising=False)
    assert redis_url_from_env() is None
    monkeypatch.setenv("CODEMODE_USAGE_REDIS_URL", "redis://local:6379")
    assert redis_url_from_env() == "redis://local:6379"
    filename = tmp_path / "redis-url"
    monkeypatch.setenv("CODEMODE_USAGE_REDIS_URL_FILE", str(filename))
    filename.write_text("rediss://private:6379\n")
    assert redis_url_from_env() == "rediss://private:6379"
    filename.write_text("\n")
    with pytest.raises(RuntimeError, match="URL file is empty"):
        redis_url_from_env()


async def test_usage_buffer_does_not_retry_ambiguous_admission(monkeypatch):
    command = AsyncMock(side_effect=RedisConnectionError("fixture response lost"))
    client = SimpleNamespace(execute_command=command, aclose=AsyncMock())
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: client)
    buffer = RedisUsageBuffer("redis://127.0.0.1:6379")
    generation = RedisGeneration(uuid4(), None, INITIAL_ID)
    monkeypatch.setattr(buffer, "generation", AsyncMock(return_value=generation))
    try:
        with pytest.raises(UsageUnavailable, match="could not be published"):
            await buffer.admit(uuid4())
        command.assert_awaited_once()
    finally:
        await buffer.close()


async def test_redis_rotation_keeps_terminal_events_in_the_admitted_generation(usage_redis):
    buffer, _, _ = usage_redis
    with pytest.raises(UsageUnavailable, match="generation unavailable"):
        await buffer.check()
    first = RedisGeneration(uuid4(), None, INITIAL_ID)
    assert await buffer.rotate(None, INITIAL_ID, first)
    await buffer.check()
    admission = await buffer.admit(uuid4())
    with pytest.raises(ValueError, match="terminal"):
        await buffer.finish(admission, UsageOutcome.ADMITTED)
    head = await buffer.tail(first.id)
    next_generation = RedisGeneration(uuid4(), first.id, head)
    assert not await buffer.rotate(first, INITIAL_ID, next_generation)
    assert await buffer.rotate(first, head, next_generation)
    with pytest.raises(UsageUnavailable, match="generation changed"):
        await buffer.finish(admission, UsageOutcome.OK, 5)
    await buffer.check()
    assert not await buffer.contains(first.id, head)
    entries = await buffer.read(next_generation.id, INITIAL_ID, count=10, block_ms=10)
    assert [fields for _, fields in entries] == [{"marker": "generation"}]


async def test_usage_rejects_pending_writes_when_the_stream_disappears(usage_redis):
    buffer, redis, prefix = usage_redis
    generation = RedisGeneration(uuid4(), None, INITIAL_ID)
    assert await buffer.rotate(None, INITIAL_ID, generation)
    await redis.unlink(f"{prefix}stream:{generation.id.hex}")
    with pytest.raises(UsageUnavailable, match="stream unavailable"):
        await buffer.check()
    with pytest.raises(UsageUnavailable, match="generation changed"):
        await buffer.admit(uuid4())


async def test_usage_replays_only_uncommitted_events(usage_redis, usage_databases, monkeypatch):
    buffer, redis, prefix = usage_redis
    worker, portal = usage_databases
    async with portal.transaction() as store:
        user = await store.upsert_principal("https://worker-fixture.invalid", uuid4().hex)

    metrics = WorkerMetrics()
    cursor = await reconcile(worker, buffer, await load_cursor(worker), metrics)
    admission = await buffer.admit(user.id)
    await buffer.finish(admission, UsageOutcome.OK, 17)
    key = f"{prefix}stream:{admission.generation.hex}"
    old_admission = UsageAdmission(
        user.id, uuid4(), datetime.now(UTC) - timedelta(days=8), admission.generation
    )
    await redis.xadd(key, UsageEvent(old_admission, UsageOutcome.ADMITTED).fields())
    await redis.xadd(key, {"malformed": "test"})

    entries = await read_batch(buffer, cursor, asyncio.Event(), metrics, batch_seconds=0.01)
    assert len(entries) == 5
    # A worker dying before commit starts again at the same durable cursor.
    cursor = await load_cursor(worker)
    assert entries == await buffer.read(admission.generation, cursor.last_id, count=10, block_ms=1)

    cleanup = buffer.trim_committed
    monkeypatch.setattr(
        buffer, "trim_committed", AsyncMock(side_effect=RedisConnectionError("fixture crash"))
    )
    with pytest.raises(RedisConnectionError, match="fixture crash"):
        await ingest_batch(worker, buffer, cursor, entries, metrics)
    monkeypatch.setattr(buffer, "trim_committed", cleanup)
    # A worker dying after commit resumes after the whole batch, even untrimmed.
    checkpoint = await reconcile(worker, buffer, await load_cursor(worker), metrics)
    assert checkpoint.last_id == entries[-1][0]
    assert not await buffer.read(admission.generation, checkpoint.last_id, count=10, block_ms=1)
    await buffer.trim_committed(admission.generation, checkpoint.last_id)
    assert await redis.xlen(key) == 0
    assert await reconcile(worker, buffer, checkpoint, metrics) == checkpoint
    async with portal.session() as session:
        usage = await session.scalar(select(DailyUsage).where(DailyUsage.principal_id == user.id))
        assert usage is not None
        assert (usage.admissions, usage.successes, usage.duration_sum_ms) == (1, 1, 17)
    assert metrics.registry.get_sample_value("codemode_usage_worker_expired_total") == 1
    assert metrics.registry.get_sample_value("codemode_usage_worker_invalid_total") == 1


async def test_usage_detects_rollback_even_when_redis_has_newer_entries(
    usage_redis, usage_databases
):
    buffer, redis, prefix = usage_redis
    worker, _ = usage_databases
    metrics = WorkerMetrics()
    cursor = await reconcile(worker, buffer, await load_cursor(worker), metrics)
    generation = cursor.generation
    assert generation is not None
    entries = await buffer.read(generation, cursor.last_id, count=10, block_ms=1)
    cursor = await ingest_batch(worker, buffer, cursor, entries, metrics)
    key = f"{prefix}stream:{generation.hex}"
    # A restored stream can receive newer IDs before the worker restarts.
    assert await redis.xlen(key) == 0
    previous_rotations = metrics.registry.get_sample_value("codemode_usage_worker_rotations_total")
    await redis.unlink(f"{prefix}checkpoint")
    await redis.xadd(key, {"marker": "generation"})
    assert await buffer.tail(generation) != cursor.last_id
    recovered = await reconcile(worker, buffer, cursor, metrics)
    assert recovered.generation != generation
    assert recovered.last_id == INITIAL_ID
    assert metrics.registry.get_sample_value("codemode_usage_worker_rotations_total") == (
        previous_rotations + 1
    )


async def test_worker_stops_after_ingesting_usage(usage_redis, usage_databases, monkeypatch):
    buffer, _, _ = usage_redis
    worker, portal = usage_databases
    async with portal.transaction() as store:
        user = await store.upsert_principal("https://worker-fixture.invalid", uuid4().hex)

    metrics = WorkerMetrics()
    stop = asyncio.Event()
    reading = asyncio.Event()
    finished = asyncio.Event()

    async def read(*args):
        reading.set()
        return await read_batch(*args, batch_seconds=0.01)

    async def ingest(database, stream, cursor, entries, metrics):
        cursor = await ingest_batch(database, stream, cursor, entries, metrics)
        if any(fields.get("outcome") == UsageOutcome.TIMEOUT for _, fields in entries):
            finished.set()
        return cursor

    monkeypatch.setattr(usage_worker, "read_batch", read)
    monkeypatch.setattr(usage_worker, "ingest_batch", ingest)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(usage_worker.run_worker(worker, buffer, stop, metrics))
        try:
            async with asyncio.timeout(5):
                await reading.wait()
                assert metrics.registry.get_sample_value("codemode_usage_worker_ready") == 1
                admission = await buffer.admit(user.id)
                await buffer.finish(admission, UsageOutcome.TIMEOUT, 9)
                await finished.wait()
                async with portal.session() as session:
                    statement = select(DailyUsage).where(DailyUsage.principal_id == user.id)
                    usage = await session.scalar(statement)
                    assert usage is not None
                    assert usage.timeouts == 1
                    assert usage.duration_sum_ms == 9
        finally:
            stop.set()
    assert metrics.registry.get_sample_value("codemode_usage_worker_ready") == 0


async def test_worker_retries_until_the_lock_and_both_dependencies_are_available(monkeypatch):
    stop = asyncio.Event()
    attempts = 0
    dependencies = iter([UsageUnavailable(), UsageCursorChangedError(), None])
    metrics = WorkerMetrics()

    @asynccontextmanager
    async def lock(_identifier):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("fixture lock is held")
        yield

    async def consume(_database, _buffer, _stop, _metrics):
        failure = next(dependencies)
        if failure is not None:
            raise failure
        stop.set()

    database = SimpleNamespace(advisory_lock=lock)
    monkeypatch.setattr(usage_worker, "_consume", consume)
    monkeypatch.setattr(usage_worker, "_RETRY_SECONDS", 0.001)
    async with asyncio.timeout(1):
        await usage_worker.run_worker(database, object(), stop, metrics)
    assert attempts == 4
    assert metrics.registry.get_sample_value("codemode_usage_worker_redis_refusals_total") == 1
    assert metrics.registry.get_sample_value("codemode_usage_worker_ready") == 0


async def test_worker_keeps_generation_prepared_before_postgres_checkpoint(
    usage_redis, usage_databases
):
    buffer, _, _ = usage_redis
    worker, _ = usage_databases
    cursor = await load_cursor(worker)
    prepared = RedisGeneration(uuid4(), cursor.generation, cursor.last_id)
    assert await buffer.rotate(None, INITIAL_ID, prepared)
    admission = await buffer.admit(uuid4())

    metrics = WorkerMetrics()
    resumed = await reconcile(worker, buffer, cursor, metrics)
    assert resumed == UsageCursor(prepared.id, INITIAL_ID)
    queued = await buffer.read(prepared.id, resumed.last_id, count=10, block_ms=1)
    assert [fields["call_id"] for _, fields in queued if "call_id" in fields] == [
        admission.call_id.hex
    ]


async def test_worker_caps_batches_at_one_thousand_events():
    generation = uuid4()
    entries = [(f"{index}-0", {"marker": "generation"}) for index in range(1, 1001)]
    buffer = SimpleNamespace(read=AsyncMock(return_value=entries))
    cursor = UsageCursor(generation, INITIAL_ID)
    batch = await read_batch(buffer, cursor, asyncio.Event(), WorkerMetrics())
    assert batch == entries
    buffer.read.assert_awaited_once_with(generation, INITIAL_ID, count=1000, block_ms=1000)


async def test_worker_refuses_to_commit_when_redis_generation_changes_after_read():
    buffer = SimpleNamespace(generation=AsyncMock(return_value=None))
    cursor = UsageCursor(uuid4(), INITIAL_ID)
    with pytest.raises(UsageUnavailable, match="changed during ingestion"):
        await ingest_batch(object(), buffer, cursor, [("1-0", {})], WorkerMetrics())
