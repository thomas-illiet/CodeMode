"""Define serializable admissions, outcomes, and terminal usage events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class UsageOutcome(StrEnum):
    """Enumerate admission and terminal outcomes recorded for tool calls."""

    ADMITTED = "admitted"
    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    NOT_DISPATCHED = "not_dispatched"


@dataclass(frozen=True, slots=True)
class UsageAdmission:
    """Identify one admitted tool call and its stream generation."""

    user_id: UUID
    call_id: UUID
    admitted_at: datetime
    generation: UUID


@dataclass(frozen=True, slots=True)
class UsageEvent:
    """Pair a usage admission with an outcome and optional duration."""

    admission: UsageAdmission
    outcome: UsageOutcome
    duration_ms: int | None = None

    def fields(self) -> dict[str, str]:
        """Serialize the event into Redis Stream string fields."""
        fields = {
            "user_id": self.admission.user_id.hex,
            "call_id": self.admission.call_id.hex,
            "admitted_at": self.admission.admitted_at.isoformat(),
            "outcome": self.outcome.value,
        }
        if self.duration_ms is not None:
            fields["duration_ms"] = str(self.duration_ms)
        return fields

    @classmethod
    def from_fields(cls, fields: dict[str, str], generation: UUID) -> UsageEvent:
        """Validate Redis Stream fields and reconstruct a usage event."""
        admitted_at = datetime.fromisoformat(fields["admitted_at"])
        if admitted_at.utcoffset() is None:
            raise ValueError("A usage event requires an offset-aware admission time.")
        outcome = UsageOutcome(fields["outcome"])
        duration = int(fields["duration_ms"]) if "duration_ms" in fields else None
        if duration is not None and (
            duration < 0 or outcome in {UsageOutcome.ADMITTED, UsageOutcome.NOT_DISPATCHED}
        ):
            raise ValueError("This usage event has an invalid duration.")
        return cls(
            UsageAdmission(
                user_id=UUID(fields["user_id"]),
                call_id=UUID(fields["call_id"]),
                admitted_at=admitted_at,
                generation=generation,
            ),
            outcome,
            duration,
        )
