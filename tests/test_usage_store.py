import os
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError, ProgrammingError

from code_mode_gateway.persistence import Database
from code_mode_gateway.persistence.models import DailyUsage, Principal
from code_mode_gateway.usage.events import UsageAdmission, UsageEvent, UsageOutcome
from code_mode_gateway.usage.report import UsageDays, read_usage
from code_mode_gateway.usage.store import (
    UsageCursor,
    UsageCursorChangedError,
    commit_batch,
    load_cursor,
    maintain_usage,
    rotate_cursor,
)


@pytest.fixture
async def usage_databases():
    urls = [os.getenv(f"CODEMODE_TEST_{role}DATABASE_URL") for role in ("", "WORKER_", "MCP_")]
    if not all(urls):
        pytest.skip("Portal, worker, and MCP PostgreSQL test connections are required.")
    databases = [Database(url) for url in urls]
    try:
        for database in databases:
            await database.check()
        yield databases
    finally:
        for database in databases:
            await database.close()


async def _principal(portal, *, admin=False):
    async with portal.transaction() as session:
        principal = await session.upsert_principal("https://usage-test.invalid", uuid4().hex)
        if admin:
            principal.is_admin = True
        return principal.id


def _call(generation, principal_id, admitted_at, outcome, duration_ms=None):
    call = UsageAdmission(principal_id, uuid4(), admitted_at, generation)
    return (
        UsageEvent(call, UsageOutcome.ADMITTED),
        UsageEvent(call, outcome, duration_ms),
    )


async def test_checkpoint_rejects_rewinds_and_invalid_generations_before_opening_a_transaction():
    database = Mock(spec=Database)
    cursor = UsageCursor(uuid4(), "20-8")
    uninitialized = UsageCursor(None, "0-0")
    with pytest.raises(ValueError, match="requires a new generation"):
        await rotate_cursor(database, cursor, cursor.generation)
    with pytest.raises(ValueError, match="Invalid Redis Stream entry ID"):
        await commit_batch(database, cursor=cursor, last_id="20", events=[])
    with pytest.raises(UsageCursorChangedError, match="does not advance"):
        await commit_batch(database, cursor=cursor, last_id="20-7", events=[])
    with pytest.raises(UsageCursorChangedError, match="does not advance"):
        await commit_batch(database, cursor=uninitialized, last_id="20-9", events=[])

    unrelated = _call(uuid4(), uuid4(), datetime.now(UTC), UsageOutcome.OK, 1)
    with pytest.raises(UsageCursorChangedError, match="another stream generation"):
        await commit_batch(database, cursor=cursor, last_id="20-9", events=unrelated)
    database.session.assert_not_called()


async def test_daily_usage_weights_totals_and_keeps_each_call_on_its_admission_day(usage_databases):
    portal, worker, _ = usage_databases
    alice = await _principal(portal)
    bob = await _principal(portal)
    admin = await _principal(portal, admin=True)
    cursor = await rotate_cursor(worker, await load_cursor(worker), uuid4())
    now = datetime.now(UTC)
    yesterday = (now - timedelta(days=1)).replace(hour=23, minute=59, second=59)
    same_instant = yesterday.astimezone(timezone(timedelta(hours=2)))
    assert same_instant.date() == now.date()
    alice_call, alice_success = _call(cursor.generation, alice, same_instant, UsageOutcome.OK, 40)
    bob_events = _call(cursor.generation, bob, now, UsageOutcome.ERROR, 100)
    first = (
        alice_call,
        *bob_events,
        *_call(cursor.generation, alice, yesterday, UsageOutcome.OK, 20),
        *_call(cursor.generation, alice, yesterday, UsageOutcome.CANCELLED),
        *_call(cursor.generation, alice, yesterday, UsageOutcome.NOT_DISPATCHED),
    )
    advanced = await commit_batch(worker, cursor=cursor, last_id="20-1", events=first)
    pending = await read_usage(portal, alice, UsageDays.SEVEN)
    assert pending.totals.calls == 2
    assert pending.totals.pending_admissions == 1
    assert pending.totals.cancellations == 1
    assert pending.series[-1].calls == 0
    assert pending.series[0].average_duration_ms is None

    await commit_batch(worker, cursor=advanced, last_id="20-2", events=[alice_success])
    with pytest.raises(UsageCursorChangedError):
        await commit_batch(worker, cursor=advanced, last_id="20-2", events=[alice_success])

    report = await read_usage(portal, None, UsageDays.SEVEN)
    assert report.totals.calls == 4
    assert report.totals.success_rate == 0.5
    assert report.totals.average_duration_ms == pytest.approx(160 / 3)
    assert report.totals.pending_admissions == 0
    assert report.series[-2].day == yesterday.date()
    assert report.series[-2].calls == 3
    assert report.series[-1].calls == 1
    assert report.updated_at is not None
    async with portal.transaction() as session:
        await session.delete_principal(admin, alice)
        await session.delete_principal(admin, bob)
    assert (await read_usage(portal, None, UsageDays.SEVEN)).totals.calls == 0


async def test_daily_usage_rollback_volume_retention_and_deleted_user(usage_databases):
    portal, worker, _ = usage_databases
    admin = await _principal(portal, admin=True)
    principal_id = await _principal(portal)
    cursor = await rotate_cursor(worker, await load_cursor(worker), uuid4())
    now = datetime.now(UTC)
    bad_event = _call(cursor.generation, principal_id, now, UsageOutcome.OK, -1)
    with pytest.raises(IntegrityError):
        await commit_batch(worker, cursor=cursor, last_id="20-1", events=bad_event)
    assert await load_cursor(worker) == cursor

    events = [
        event
        for _ in range(500)
        for event in _call(cursor.generation, principal_id, now, UsageOutcome.TIMEOUT, 1)
    ]
    advanced = await commit_batch(worker, cursor=cursor, last_id="20-1", events=events)
    async with portal.session() as session:
        rows = (
            await session.scalars(select(DailyUsage).where(DailyUsage.principal_id == principal_id))
        ).all()
    assert len(rows) == 1
    assert rows[0].timeouts == 500

    outside_retention = [
        *_call(cursor.generation, principal_id, now - timedelta(days=90), UsageOutcome.OK, 2),
        *_call(cursor.generation, principal_id, now + timedelta(days=1), UsageOutcome.OK, 2),
    ]
    advanced = await commit_batch(worker, cursor=advanced, last_id="20-2", events=outside_retention)
    async with portal.session() as session:
        days = (
            await session.scalars(
                select(DailyUsage.day).where(DailyUsage.principal_id == principal_id)
            )
        ).all()
    assert days == [now.date()]

    async with worker.session() as session, session.begin():
        await session.execute(
            insert(DailyUsage).values(
                day=now.date() - timedelta(days=90),
                principal_id=principal_id,
                errors=1,
            )
        )
    await maintain_usage(worker)
    async with portal.session() as session:
        days = (
            await session.scalars(
                select(DailyUsage.day).where(DailyUsage.principal_id == principal_id)
            )
        ).all()
    assert days == [now.date()]

    async with portal.transaction() as session:
        await session.delete_principal(admin, principal_id)
    await commit_batch(worker, cursor=advanced, last_id="20-3", events=events[:2])
    assert (await load_cursor(worker)).last_id == "20-3"
    assert (await read_usage(portal, principal_id, UsageDays.NINETY)).totals.calls == 0


async def test_daily_usage_sql_roles_limit_the_worker_and_gateways(usage_databases):
    portal, worker, mcp = usage_databases
    async with worker.session() as session:
        with pytest.raises(ProgrammingError):
            await session.execute(select(Principal.issuer))
    async with portal.session() as session:
        with pytest.raises(ProgrammingError):
            await session.execute(update(DailyUsage).values(errors=0))
    async with mcp.session() as session:
        with pytest.raises(ProgrammingError):
            await session.execute(select(DailyUsage.day))
