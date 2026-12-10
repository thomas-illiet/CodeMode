from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from code_mode_gateway.persistence import Database
from code_mode_gateway.usage.report import UsageDays, read_usage


def _database_with_rows(rows):
    database = MagicMock(spec=Database)
    result = MagicMock()
    result.mappings.return_value = rows
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    database.session.return_value.__aenter__.return_value = session
    return database


def _usage_row(day, *, calls, successes, errors=0, updated_at=None):
    has_measured_call = calls > 0
    return {
        "day": day,
        "calls": calls,
        "successes": successes,
        "errors": errors,
        "timeouts": 0,
        "cancellations": 0,
        "pending_admissions": 0,
        "duration_sum_ms": 25 if has_measured_call else 0,
        "duration_count": 1 if has_measured_call else 0,
        "average_duration_ms": 25.0 if has_measured_call else None,
        "success_rate": successes / calls if calls else None,
        "updated_at": updated_at,
    }


async def test_read_usage_fills_missing_days_for_a_principal():
    now = datetime.now(UTC)
    activity_day = now.date() - timedelta(days=2)
    principal_id = uuid4()
    database = _database_with_rows(
        [
            _usage_row(activity_day, calls=2, successes=1, errors=1),
            _usage_row(None, calls=2, successes=1, errors=1, updated_at=now),
        ]
    )

    report = await read_usage(database, principal_id, UsageDays.SEVEN)

    assert report.scope == "self"
    assert report.days is UsageDays.SEVEN
    assert report.through_day == now.date()
    assert report.updated_at == now
    assert report.totals.calls == 2
    assert len(report.series) == UsageDays.SEVEN
    assert next(day for day in report.series if day.day == activity_day).errors == 1
    assert sum(day.calls for day in report.series) == 2


async def test_read_usage_returns_a_gap_free_empty_global_report():
    database = _database_with_rows([_usage_row(None, calls=0, successes=0)])

    report = await read_usage(database, None, UsageDays.THIRTY)

    assert report.scope == "global"
    assert len(report.series) == UsageDays.THIRTY
    assert all(day.calls == 0 for day in report.series)
    assert report.totals.average_duration_ms is None
    assert report.totals.success_rate is None
