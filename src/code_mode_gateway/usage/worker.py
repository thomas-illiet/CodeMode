"""Consume Redis usage events into PostgreSQL with recovery and metrics."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from contextlib import AsyncExitStack, suppress
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from code_mode_gateway.observability.logging import configure_logging
from code_mode_gateway.persistence.database import Database, database_url_from_env
from code_mode_gateway.usage.events import UsageEvent
from code_mode_gateway.usage.redis_buffer import (
    INITIAL_ID,
    RedisGeneration,
    RedisUsageBuffer,
    UsageUnavailable,
    redis_url_from_env,
)
from code_mode_gateway.usage.store import (
    UsageCursorChangedError,
    commit_batch,
    load_cursor,
    maintain_usage,
    rotate_cursor,
)

if TYPE_CHECKING:
    from code_mode_gateway.usage.redis_buffer import StreamEntry
    from code_mode_gateway.usage.store import UsageCursor

_LOG = logging.getLogger(__name__)
_WORKER_LOCK = 0x434D5553
MAX_BATCH_SIZE = 1000
MAX_BATCH_SECONDS = 60.0
_READ_INTERVAL_MS = 1000
_HEARTBEAT_SECONDS = 60
_MAX_AGE = timedelta(days=7)
_RETRY_SECONDS = 1.0


class WorkerMetrics:
    """Own the isolated Prometheus metrics exported by the usage worker."""

    def __init__(self) -> None:
        """Create the worker registry and its readiness and outcome metrics."""
        self.registry = CollectorRegistry()
        self.ready = Gauge(
            "codemode_usage_worker_ready", "Usage worker is consuming", registry=self.registry
        )
        self.lag = Gauge(
            "codemode_usage_worker_lag_seconds",
            "Age of the oldest usage event in the current batch",
            registry=self.registry,
        )
        self.expired = Counter(
            "codemode_usage_worker_expired_total", "Expired usage events", registry=self.registry
        )
        self.invalid = Counter(
            "codemode_usage_worker_invalid_total", "Invalid usage events", registry=self.registry
        )
        self.refusals = Counter(
            "codemode_usage_worker_redis_refusals_total",
            "Usage worker attempts rejected by Redis",
            registry=self.registry,
        )
        self.rotations = Counter(
            "codemode_usage_worker_rotations_total",
            "Redis usage generation recovered after loss or rollback",
            registry=self.registry,
        )
        self.batches = Counter(
            "codemode_usage_worker_batches_total",
            "Usage batches committed to PostgreSQL",
            registry=self.registry,
        )


async def reconcile(
    database: Database, buffer: RedisUsageBuffer, cursor: UsageCursor, metrics: WorkerMetrics
) -> UsageCursor:
    """Reconcile Redis and PostgreSQL cursors after loss or partial rotation."""
    generation = await buffer.generation()
    if generation is not None:
        if generation.id == cursor.generation and await buffer.contains(
            generation.id, cursor.last_id
        ):
            return cursor
        if (
            generation.previous_id == cursor.generation
            and generation.previous_cursor == cursor.last_id
            and await buffer.contains(generation.id, INITIAL_ID)
        ):
            # Redis was changed before SQL could save the new cursor.
            return await rotate_cursor(database, cursor, generation.id)

    replacement = RedisGeneration(uuid4(), cursor.generation, cursor.last_id)
    tail = await buffer.tail(generation.id) if generation is not None else INITIAL_ID
    if not await buffer.rotate(generation, tail, replacement):
        raise UsageUnavailable("Usage stream changed during recovery.")
    if cursor.generation is not None:
        metrics.rotations.inc()
        _LOG.warning("usage_stream_generation_recovered")
    return await rotate_cursor(database, cursor, replacement.id)


async def read_batch(
    buffer: RedisUsageBuffer,
    cursor: UsageCursor,
    stop: asyncio.Event,
    metrics: WorkerMetrics,
    *,
    batch_seconds: float = MAX_BATCH_SECONDS,
) -> list[StreamEntry]:
    """Read a size- and time-bounded batch from the active stream."""
    if cursor.generation is None:
        raise UsageUnavailable("Usage stream generation unavailable.")
    entries: list[StreamEntry] = []
    after = cursor.last_id
    deadline: float | None = None
    while not stop.is_set() and len(entries) < MAX_BATCH_SIZE:
        wait_ms = _READ_INTERVAL_MS
        if deadline is not None:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            wait_ms = min(wait_ms, remaining_ms)
        incoming = await buffer.read(
            cursor.generation, after, count=MAX_BATCH_SIZE - len(entries), block_ms=wait_ms
        )
        if incoming:
            if deadline is None:
                deadline = time.monotonic() + batch_seconds
            entries.extend(incoming)
            after = incoming[-1][0]
            started_ms = int(entries[0][0].split("-", 1)[0])
            metrics.lag.set(max(0.0, time.time() - started_ms / 1000))
        elif not entries:
            metrics.lag.set(0)
            break
    return entries


async def ingest_batch(
    database: Database,
    buffer: RedisUsageBuffer,
    cursor: UsageCursor,
    entries: list[StreamEntry],
    metrics: WorkerMetrics,
) -> UsageCursor:
    """Validate, commit, count, and trim one Redis entry batch."""
    if not entries:
        return cursor
    generation = await buffer.generation()
    if (
        generation is None
        or generation.id != cursor.generation
        or not await buffer.contains(generation.id, cursor.last_id)
        or not await buffer.contains(generation.id, entries[-1][0])
    ):
        raise UsageUnavailable("Usage stream changed during ingestion.")

    now = datetime.now(UTC)
    events: list[UsageEvent] = []
    expired = 0
    invalid = 0
    for _, fields in entries:
        if fields == {"marker": "generation"}:
            continue
        try:
            event = UsageEvent.from_fields(fields, generation.id)
        except (KeyError, ValueError):
            invalid += 1
            continue
        if event.admission.admitted_at < now - _MAX_AGE:
            expired += 1
        else:
            events.append(event)

    updated = await commit_batch(database, cursor=cursor, last_id=entries[-1][0], events=events)
    metrics.batches.inc()
    metrics.expired.inc(expired)
    metrics.invalid.inc(invalid)
    await buffer.trim_committed(generation.id, updated.last_id)
    return updated


async def _consume(
    database: Database, buffer: RedisUsageBuffer, stop: asyncio.Event, metrics: WorkerMetrics
) -> None:
    """Continuously reconcile, maintain, read, and ingest usage events."""
    cursor = await reconcile(database, buffer, await load_cursor(database), metrics)
    if cursor.generation is not None and cursor.last_id != INITIAL_ID:
        await buffer.trim_committed(cursor.generation, cursor.last_id)
    metrics.ready.set(1)
    next_maintenance = 0.0
    while not stop.is_set():
        cursor = await reconcile(database, buffer, cursor, metrics)
        if time.monotonic() >= next_maintenance:
            await maintain_usage(database)
            next_maintenance = time.monotonic() + _HEARTBEAT_SECONDS
        entries = await read_batch(buffer, cursor, stop, metrics)
        cursor = await ingest_batch(database, buffer, cursor, entries, metrics)


async def _wait_to_retry(stop: asyncio.Event) -> None:
    """Wait for a bounded retry delay unless shutdown is requested."""
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=_RETRY_SECONDS)


async def run_worker(
    database: Database, buffer: RedisUsageBuffer, stop: asyncio.Event, metrics: WorkerMetrics
) -> None:
    """Run the resilient worker loop under a singleton advisory lock."""
    while not stop.is_set():
        try:
            async with AsyncExitStack() as stack:
                try:
                    await stack.enter_async_context(database.advisory_lock(_WORKER_LOCK))
                except RuntimeError:
                    _LOG.info("usage_worker_waiting_for_lock")
                else:
                    await _consume(database, buffer, stop, metrics)
        except (RedisError, UsageUnavailable):
            metrics.refusals.inc()
            _LOG.warning("usage_worker_redis_retry")
        except (SQLAlchemyError, UsageCursorChangedError):
            _LOG.warning("usage_worker_database_retry")
        finally:
            metrics.ready.set(0)
        if not stop.is_set():
            await _wait_to_retry(stop)


async def _main(metrics: WorkerMetrics) -> None:
    """Build worker dependencies and coordinate graceful signal shutdown."""
    redis_url = redis_url_from_env()
    if redis_url is None:
        raise RuntimeError("The usage worker requires a Redis URL.")
    database = Database(database_url_from_env())
    buffer = RedisUsageBuffer(redis_url, socket_timeout=2.0)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    for signum in signals:
        loop.add_signal_handler(signum, stop.set)
    try:
        await database.check()
        await run_worker(database, buffer, stop, metrics)
    finally:
        for signum in signals:
            loop.remove_signal_handler(signum)
        try:
            await buffer.close()
        finally:
            await database.close()


def main() -> None:
    """Start worker metrics, logging, and the asynchronous consumption loop."""
    configure_logging()
    metrics = WorkerMetrics()
    port = int(os.getenv("CODEMODE_USAGE_WORKER_METRICS_PORT", "9090"))
    server, thread = start_http_server(port, registry=metrics.registry)
    try:
        asyncio.run(_main(metrics))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
