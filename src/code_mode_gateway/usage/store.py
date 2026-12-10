"""Commit Redis usage batches and maintain PostgreSQL daily counters."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Date, Uuid, column, delete, func, select, update, values
from sqlalchemy.dialects.postgresql import insert

from code_mode_gateway.persistence.models import DailyUsage, Principal, UsageIngestion
from code_mode_gateway.usage.events import UsageOutcome

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from code_mode_gateway.persistence import Database
    from code_mode_gateway.usage.events import UsageEvent

_RETENTION = timedelta(days=89)
_STREAM_ID = re.compile(r"(0|[1-9][0-9]{0,19})-(0|[1-9][0-9]{0,19})")
_COUNTER_COLUMNS = (
    "admissions",
    "closed_admissions",
    "successes",
    "errors",
    "timeouts",
    "cancellations",
    "duration_sum_ms",
    "duration_count",
)
_DISPATCHED_OUTCOMES = {
    UsageOutcome.OK: "successes",
    UsageOutcome.ERROR: "errors",
    UsageOutcome.TIMEOUT: "timeouts",
    UsageOutcome.CANCELLED: "cancellations",
}


@dataclass(frozen=True)
class UsageCursor:
    """Identify the committed position within one usage stream generation."""

    generation: UUID | None
    last_id: str


class UsageCursorChangedError(RuntimeError):
    """Another commit or a stream generation change invalidated the batch."""


def _ordered_id(stream_id: str) -> tuple[int, int]:
    """Parse a Redis Stream ID into a monotonically comparable tuple."""
    match = _STREAM_ID.fullmatch(stream_id)
    if match is None:
        raise ValueError("Invalid Redis Stream entry ID.")
    return int(match[1]), int(match[2])


async def load_cursor(database: Database) -> UsageCursor:
    """Load the singleton PostgreSQL usage-ingestion cursor."""
    async with database.session() as session:
        row = (
            await session.execute(
                select(UsageIngestion.generation, UsageIngestion.last_id).where(
                    UsageIngestion.id == 1
                )
            )
        ).one()
    return UsageCursor(row.generation, row.last_id)


async def _advance(
    session: AsyncSession,
    previous: UsageCursor,
    cursor: UsageCursor,
    *,
    heartbeat: bool = False,
) -> None:
    """Advance the cursor with optimistic concurrency and optional heartbeat."""
    changes: dict[str, object] = {"generation": cursor.generation, "last_id": cursor.last_id}
    if heartbeat:
        changes["updated_at"] = func.now()
    position = await session.scalar(
        update(UsageIngestion)
        .where(
            UsageIngestion.id == 1,
            UsageIngestion.generation == previous.generation,
            UsageIngestion.last_id == previous.last_id,
        )
        .values(**changes)
        .returning(UsageIngestion.id)
    )
    if position is None:
        raise UsageCursorChangedError("The usage checkpoint has changed.")


async def rotate_cursor(database: Database, previous: UsageCursor, generation: UUID) -> UsageCursor:
    """Move the persisted cursor to a distinct stream generation."""
    if generation == previous.generation:
        raise ValueError("The usage stream requires a new generation.")
    cursor = UsageCursor(generation, "0-0")
    async with database.session() as session, session.begin():
        await _advance(session, previous, cursor)
    return cursor


def _day_counters(events: Sequence[UsageEvent]) -> dict[tuple[date, UUID], Counter[str]]:
    """Aggregate valid retained events into per-day principal counters."""
    today = datetime.now(UTC).date()
    first_day = today - _RETENTION
    totals: dict[tuple[date, UUID], Counter[str]] = defaultdict(Counter)
    for event in events:
        admission = event.admission
        day = admission.admitted_at.astimezone(UTC).date()
        if not first_day <= day <= today:
            continue
        counters = totals[day, admission.user_id]
        if event.outcome is UsageOutcome.ADMITTED:
            counters["admissions"] += 1
            continue
        counters["closed_admissions"] += 1
        if event.outcome is UsageOutcome.NOT_DISPATCHED:
            continue
        counters[_DISPATCHED_OUTCOMES[event.outcome]] += 1
        if event.duration_ms is not None:
            counters["duration_sum_ms"] += event.duration_ms
            counters["duration_count"] += 1
    return totals


async def _write_totals(
    session: AsyncSession, totals: dict[tuple[date, UUID], Counter[str]]
) -> None:
    """Upsert a batch of counter deltas for existing principals."""
    if not totals:
        return
    batch = values(
        column("day", Date()),
        column("principal_id", Uuid()),
        *(column(name, BigInteger()) for name in _COUNTER_COLUMNS),
        name="usage_batch",
    ).data(
        [
            (day, principal_id, *(counters[name] for name in _COUNTER_COLUMNS))
            for (day, principal_id), counters in totals.items()
        ]
    )
    existing_principals = select(*batch.c).select_from(
        batch.join(Principal.__table__, Principal.id == batch.c.principal_id)
    )
    usage_table = DailyUsage.__table__
    statement = insert(DailyUsage).from_select(
        ("day", "principal_id", *_COUNTER_COLUMNS), existing_principals
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[usage_table.c.day, usage_table.c.principal_id],
            set_={
                name: usage_table.c[name] + statement.excluded[name] for name in _COUNTER_COLUMNS
            },
        )
    )


async def commit_batch(
    database: Database, *, cursor: UsageCursor, last_id: str, events: Sequence[UsageEvent]
) -> UsageCursor:
    """Atomically commit usage counters and advance their stream cursor."""
    if cursor.generation is None or _ordered_id(last_id) <= _ordered_id(cursor.last_id):
        raise UsageCursorChangedError("The usage batch does not advance the checkpoint.")
    if any(event.admission.generation != cursor.generation for event in events):
        raise UsageCursorChangedError("The usage batch belongs to another stream generation.")
    next_cursor = UsageCursor(cursor.generation, last_id)
    totals = _day_counters(events)
    async with database.session() as session, session.begin():
        await _advance(session, cursor, next_cursor, heartbeat=True)
        await _write_totals(session, totals)
    return next_cursor


async def maintain_usage(database: Database) -> None:
    """Delete expired daily counters and update the ingestion heartbeat."""
    first_day = datetime.now(UTC).date() - _RETENTION
    async with database.session() as session, session.begin():
        await session.execute(delete(DailyUsage).where(DailyUsage.day < first_day))
        await session.execute(
            update(UsageIngestion).where(UsageIngestion.id == 1).values(updated_at=func.now())
        )
