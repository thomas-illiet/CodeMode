"""Benchmark result types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


class BenchmarkError(RuntimeError):
    """Raised when correctness or the token-reduction gate fails."""


@dataclass(frozen=True, slots=True)
class TokenBreakdown:
    """Record token costs by model-visible payload category."""

    definitions: int
    arguments: int
    code: int
    results: int

    @property
    def total(self) -> int:
        """Return the aggregate token count across all categories."""
        return self.definitions + self.arguments + self.code + self.results


@dataclass(frozen=True, slots=True)
class WorkflowMeasurement:
    """Record correctness, latency, and token metrics for one workflow."""

    workflow: str
    tokens: TokenBreakdown
    round_trips: int
    elapsed_ms: float
    result: dict[str, int]


@dataclass(frozen=True, slots=True)
class ModeSummary:
    """Summarize benchmark measurements for one execution mode."""

    mode: Literal["baseline", "code"]
    exposed_tools: int
    catalog_round_trips: int
    workflows: tuple[WorkflowMeasurement, ...]
    p50_tokens: int
    p95_tokens: int
    p50_latency_ms: float
    p95_latency_ms: float
    p50_round_trips: int
    p95_round_trips: int

    @property
    def total_tokens(self) -> int:
        """Return the tokens consumed by every measured workflow."""
        return sum(item.tokens.total for item in self.workflows)


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    """Compare baseline and Code Mode benchmark results."""

    baseline: ModeSummary
    code_mode: ModeSummary
    token_reduction: float
    minimum_token_reduction: float
    results_match: bool
