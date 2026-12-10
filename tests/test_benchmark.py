from __future__ import annotations

import pytest
from benchmarks.catalog import TOTAL_TOOLS, WORKFLOW_COUNT
from benchmarks.runner import MINIMUM_TOKEN_REDUCTION, run_benchmark


@pytest.mark.asyncio
async def test_code_mode_reduces_tokens_without_changing_results() -> None:
    report = await run_benchmark()

    assert report.results_match
    assert report.token_reduction >= MINIMUM_TOKEN_REDUCTION
    assert report.baseline.exposed_tools == TOTAL_TOOLS
    assert report.code_mode.exposed_tools == 3
    assert len(report.baseline.workflows) == WORKFLOW_COUNT
    assert len(report.code_mode.workflows) == WORKFLOW_COUNT
    assert report.baseline.p50_tokens > report.code_mode.p50_tokens
    assert report.baseline.p95_tokens > report.code_mode.p95_tokens
    assert report.baseline.p50_round_trips == 3
    assert report.code_mode.p50_round_trips == 3
