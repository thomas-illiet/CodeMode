"""Human-readable benchmark reporting."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchmarks.models import BenchmarkReport, ModeSummary


def _row(summary: ModeSummary) -> str:
    """Format one mode summary as an aligned report row."""
    return (
        f"{summary.mode:<10} "
        f"{summary.exposed_tools:>13} "
        f"{summary.p50_tokens:>12} "
        f"{summary.p95_tokens:>12} "
        f"{summary.p50_latency_ms:>9.2f} "
        f"{summary.p95_latency_ms:>9.2f} "
        f"{summary.p50_round_trips:>11} "
        f"{summary.p95_round_trips:>11}"
    )


def render_report(report: BenchmarkReport) -> str:
    """Render a complete human-readable benchmark report."""
    header = (
        "mode       exposed_tools   p50_tokens   p95_tokens    p50_ms    p95_ms   "
        "p50_rounds   p95_rounds"
    )
    separator = "-" * len(header)
    reduction = report.token_reduction * 100
    gate = report.minimum_token_reduction * 100
    return "\n".join(
        (
            "Code Mode deterministic token benchmark (cl100k_base)",
            header,
            separator,
            _row(report.baseline),
            _row(report.code_mode),
            "",
            f"Aggregate token reduction: {reduction:.2f}% (required: {gate:.2f}%)",
            f"Workflow results identical: {str(report.results_match).lower()}",
            (
                "Each latency sample uses the local in-memory fixture and runs from a forced "
                "catalog round trip through the final MCP tool result."
            ),
            (
                "Client connection, tokenizer initialization, and token counting are excluded; "
                "tool definitions are charged once per workflow."
            ),
            (
                "Round-trip percentiles count model-visible tool calls after the one catalog "
                "round trip included in each latency sample."
            ),
            "",
        )
    )
