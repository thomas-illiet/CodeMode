"""Query daily usage counters and build gap-free portal reports."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from enum import IntEnum
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel
from sqlalchemy import Float, cast, func, select, tuple_

from code_mode_gateway.persistence.models import DailyUsage, UsageIngestion

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import Select

    from code_mode_gateway.persistence import Database

type UsageScope = Literal["self", "global"]


class UsageDays(IntEnum):
    """Enumerate the supported usage-report windows in days."""

    SEVEN = 7
    THIRTY = 30
    NINETY = 90


class UsageTotals(BaseModel):
    """Contain aggregate call, outcome, and duration counters."""

    calls: int
    successes: int
    errors: int
    timeouts: int
    cancellations: int
    pending_admissions: int
    duration_sum_ms: int
    duration_count: int
    average_duration_ms: float | None
    success_rate: float | None


class UsageDay(UsageTotals):
    """Associate usage totals with one UTC calendar day."""

    day: date


class UsageReport(BaseModel):
    """Contain aggregate and daily usage for one report scope."""

    scope: UsageScope
    days: UsageDays
    through_day: date
    updated_at: datetime | None
    totals: UsageTotals
    series: list[UsageDay]


_EMPTY_TOTALS = UsageTotals(
    calls=0,
    successes=0,
    errors=0,
    timeouts=0,
    cancellations=0,
    pending_admissions=0,
    duration_sum_ms=0,
    duration_count=0,
    average_duration_ms=None,
    success_rate=None,
)


def _report_query(first_day: date, through_day: date, principal_id: UUID | None) -> Select:
    """Build the grouped daily and total usage query for a report scope."""
    successes = func.coalesce(func.sum(DailyUsage.successes), 0)
    errors = func.coalesce(func.sum(DailyUsage.errors), 0)
    timeouts = func.coalesce(func.sum(DailyUsage.timeouts), 0)
    cancellations = func.coalesce(func.sum(DailyUsage.cancellations), 0)
    calls = successes + errors + timeouts + cancellations
    durations = func.coalesce(func.sum(DailyUsage.duration_sum_ms), 0)
    measured = func.coalesce(func.sum(DailyUsage.duration_count), 0)

    query = (
        select(
            DailyUsage.day,
            calls.label("calls"),
            successes.label("successes"),
            errors.label("errors"),
            timeouts.label("timeouts"),
            cancellations.label("cancellations"),
            func.greatest(
                func.coalesce(func.sum(DailyUsage.admissions), 0)
                - func.coalesce(func.sum(DailyUsage.closed_admissions), 0),
                0,
            ).label("pending_admissions"),
            durations.label("duration_sum_ms"),
            measured.label("duration_count"),
            (cast(durations, Float) / func.nullif(measured, 0)).label("average_duration_ms"),
            (cast(successes, Float) / func.nullif(calls, 0)).label("success_rate"),
            select(UsageIngestion.updated_at)
            .where(UsageIngestion.id == 1)
            .scalar_subquery()
            .label("updated_at"),
        )
        .where(DailyUsage.day.between(first_day, through_day))
        .group_by(func.grouping_sets(tuple_(DailyUsage.day), tuple_()))
    )
    if principal_id is not None:
        query = query.where(DailyUsage.principal_id == principal_id)
    return query


async def read_usage(database: Database, principal_id: UUID | None, days: UsageDays) -> UsageReport:
    """Return a gap-free UTC usage report for one principal or all principals."""
    through_day = datetime.now(UTC).date()
    first_day = through_day - timedelta(days=days - 1)
    async with database.session() as session:
        result = await session.execute(_report_query(first_day, through_day, principal_id))
        totals, by_day = None, {}
        for row in result.mappings():
            if row["day"] is None:
                totals = row
            else:
                by_day[row["day"]] = UsageDay.model_validate(row)

    series = []
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        series.append(by_day.get(day) or UsageDay(day=day, **_EMPTY_TOTALS.model_dump()))

    # GROUPING SETS always produces one totals row, including when there is no activity.
    assert totals is not None  # noqa: S101
    return UsageReport(
        scope="global" if principal_id is None else "self",
        days=days,
        through_day=through_day,
        updated_at=totals["updated_at"],
        totals=UsageTotals.model_validate(totals),
        series=series,
    )
