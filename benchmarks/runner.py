"""Execute equivalent workflows through baseline and Code Mode servers."""

from __future__ import annotations

import json
import math
from time import perf_counter_ns
from typing import TYPE_CHECKING, Literal, NoReturn

from fastmcp import Client, FastMCP
from mcp_types import TextContent

from benchmarks.catalog import (
    TOTAL_TOOLS,
    Workflow,
    make_synthetic_tools,
    make_workflows,
)
from benchmarks.models import (
    BenchmarkError,
    BenchmarkReport,
    ModeSummary,
    TokenBreakdown,
    WorkflowMeasurement,
)
from benchmarks.tokens import TokenCounter, serialize_result, serialize_tools
from code_mode_gateway.orchestration import create_transform

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastmcp.client.client import CallToolResult

MINIMUM_TOKEN_REDUCTION = 0.70
_TRANSFORMED_TOOLS = frozenset({"search", "get_schema", "execute"})


def _fail(message: str) -> NoReturn:
    """Raise a benchmark failure with the supplied diagnostic."""
    raise BenchmarkError(message)


def _percentile(values: Sequence[int], percentile: float) -> int:
    """Return a nearest-rank percentile from integer samples."""
    if not values:
        _fail("cannot compute a percentile for an empty sample")
    ordered = sorted(values)
    index = max(math.ceil(len(ordered) * percentile) - 1, 0)
    return ordered[index]


def _summary(
    mode: Literal["baseline", "code"],
    exposed_tools: int,
    workflows: list[WorkflowMeasurement],
) -> ModeSummary:
    """Aggregate workflow measurements into percentile statistics."""
    totals = [item.tokens.total for item in workflows]
    rounds = [item.round_trips for item in workflows]
    latencies = [item.elapsed_ms for item in workflows]
    return ModeSummary(
        mode=mode,
        exposed_tools=exposed_tools,
        catalog_round_trips=1,
        workflows=tuple(workflows),
        p50_tokens=_percentile(totals, 0.50),
        p95_tokens=_percentile(totals, 0.95),
        p50_latency_ms=_percentile_ms(latencies, 0.50),
        p95_latency_ms=_percentile_ms(latencies, 0.95),
        p50_round_trips=_percentile(rounds, 0.50),
        p95_round_trips=_percentile(rounds, 0.95),
    )


def _percentile_ms(values: Sequence[float], percentile: float) -> float:
    """Return a nearest-rank percentile from latency samples."""
    if not values:
        _fail("cannot compute a latency percentile for an empty sample")
    ordered = sorted(values)
    index = max(math.ceil(len(ordered) * percentile) - 1, 0)
    return ordered[index]


def _milliseconds(started_ns: int) -> float:
    """Return elapsed milliseconds since a performance-counter reading."""
    return (perf_counter_ns() - started_ns) / 1_000_000


def _arguments(workflow: Workflow, value: int) -> dict[str, object]:
    """Build deterministic arguments for one workflow tool call."""
    return {
        "value": value,
        "account": workflow.account,
        "priority": workflow.priority,
        "mode": "preview",
    }


def _structured_result(result: CallToolResult) -> dict[str, int]:
    """Validate and return an integer-valued structured tool result."""
    structured = result.structured_content
    if not isinstance(structured, dict):
        _fail("tool returned no structured object")
    if not all(
        isinstance(key, str) and isinstance(value, int) for key, value in structured.items()
    ):
        _fail("tool returned an unexpected structured object")
    return dict(structured)


def _result_text(result: CallToolResult) -> str:
    """Join all textual content blocks in a tool result."""
    return "\n".join(block.text for block in result.content if isinstance(block, TextContent))


def _execute_code(workflow: Workflow) -> str:
    """Generate Code Mode source that executes every workflow stage."""
    lines: list[str] = []
    previous = str(workflow.initial_value)
    for index, name in enumerate(workflow.tool_names):
        variable = f"step_{index}"
        arguments = _arguments(workflow, workflow.initial_value)
        arguments["value"] = f"__VALUE_{index}__"
        encoded = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
        encoded = encoded.replace(f'"__VALUE_{index}__"', previous)
        lines.append(f"{variable} = await call_tool({name!r}, {encoded})")
        previous = f'{variable}["value"]'
    lines.append(f"return {variable}")
    return "\n".join(lines)


def _call_tokens(counter: TokenCounter, name: str, arguments: object) -> int:
    """Count tokens in one model-visible tool-call payload."""
    return counter.json_tokens({"name": name, "arguments": arguments})


async def _run_baseline(
    client: Client,
    workflows: tuple[Workflow, ...],
    counter: TokenCounter,
) -> ModeSummary:
    """Execute workflows against the full baseline tool catalog."""
    measurements: list[WorkflowMeasurement] = []
    for workflow in workflows:
        started_ns = perf_counter_ns()
        tools = await client.list_tools(cache_mode="refresh")
        value = workflow.initial_value
        calls: list[tuple[str, dict[str, object], CallToolResult]] = []
        for index, name in enumerate(workflow.tool_names):
            arguments = _arguments(workflow, value)
            result = await client.call_tool(name, arguments)
            calls.append((name, arguments, result))
            if index < len(workflow.tool_names) - 1:
                value = _structured_result(result)["value"]
        elapsed_ms = _milliseconds(started_ns)

        if len(tools) != TOTAL_TOOLS:
            _fail(f"baseline exposed {len(tools)} tools instead of {TOTAL_TOOLS}")
        if not calls:
            _fail(f"workflow {workflow.name} did not call any tools")
        final = _structured_result(calls[-1][2])
        catalog_tokens = counter.json_tokens(serialize_tools(tools))
        argument_tokens = 0
        result_tokens = 0
        for name, arguments, result in calls:
            argument_tokens += _call_tokens(counter, name, arguments)
            result_tokens += counter.json_tokens(serialize_result(result))
        measurements.append(
            WorkflowMeasurement(
                workflow=workflow.name,
                tokens=TokenBreakdown(
                    definitions=catalog_tokens,
                    arguments=argument_tokens,
                    code=0,
                    results=result_tokens,
                ),
                round_trips=len(workflow.tool_names),
                elapsed_ms=elapsed_ms,
                result=final,
            )
        )
    return _summary("baseline", TOTAL_TOOLS, measurements)


async def _run_code_mode(
    client: Client,
    workflows: tuple[Workflow, ...],
    counter: TokenCounter,
) -> ModeSummary:
    """Execute workflows through search, schema, and Code Mode tools."""
    measurements: list[WorkflowMeasurement] = []
    for workflow in workflows:
        search_arguments = {"query": workflow.query, "detail": "brief", "limit": 10}
        schema_arguments = {"tools": list(workflow.tool_names), "detail": "detailed"}
        code = _execute_code(workflow)
        execute_arguments = {"code": code}

        started_ns = perf_counter_ns()
        tools = await client.list_tools(cache_mode="refresh")
        search_result = await client.call_tool("search", search_arguments)
        schema_result = await client.call_tool("get_schema", schema_arguments)
        execute_result = await client.call_tool("execute", execute_arguments)
        elapsed_ms = _milliseconds(started_ns)

        names = {tool.name for tool in tools}
        if names != _TRANSFORMED_TOOLS:
            _fail(f"Code Mode exposed unexpected tools: {sorted(names)}")
        search_text = _result_text(search_result)
        if not all(name in search_text for name in workflow.tool_names):
            _fail(f"search did not discover every tool for {workflow.name}")
        schema_text = _result_text(schema_result)
        if not all(name in schema_text for name in workflow.tool_names):
            _fail(f"schema lookup omitted a tool for {workflow.name}")
        final = _structured_result(execute_result)

        catalog_tokens = counter.json_tokens(serialize_tools(tools))
        argument_tokens = _call_tokens(counter, "search", search_arguments)
        argument_tokens += _call_tokens(counter, "get_schema", schema_arguments)
        code_tokens = _call_tokens(counter, "execute", execute_arguments)
        result_tokens = counter.json_tokens(serialize_result(search_result))
        result_tokens += counter.json_tokens(serialize_result(schema_result))
        result_tokens += counter.json_tokens(serialize_result(execute_result))

        measurements.append(
            WorkflowMeasurement(
                workflow=workflow.name,
                tokens=TokenBreakdown(
                    definitions=catalog_tokens,
                    arguments=argument_tokens,
                    code=code_tokens,
                    results=result_tokens,
                ),
                round_trips=3,
                elapsed_ms=elapsed_ms,
                result=final,
            )
        )
    return _summary("code", len(_TRANSFORMED_TOOLS), measurements)


async def run_benchmark(
    minimum_token_reduction: float = MINIMUM_TOKEN_REDUCTION,
) -> BenchmarkReport:
    """Run both benchmark modes and enforce correctness and reduction gates."""
    workflows = make_workflows()
    counter = TokenCounter.cl100k_base()

    baseline_server = FastMCP("benchmark-baseline", tools=make_synthetic_tools())
    code_server = FastMCP(
        "benchmark-code-mode",
        tools=make_synthetic_tools(),
        transforms=[create_transform("code")],
    )

    async with Client(baseline_server) as baseline_client:
        baseline = await _run_baseline(
            baseline_client,
            workflows,
            counter,
        )

    async with Client(code_server) as code_client:
        code_mode = await _run_code_mode(code_client, workflows, counter)

    baseline_results = [item.result for item in baseline.workflows]
    code_results = [item.result for item in code_mode.workflows]
    results_match = baseline_results == code_results
    if not results_match:
        _fail("baseline and Code Mode workflow results differ")

    token_reduction = 1 - (code_mode.total_tokens / baseline.total_tokens)
    if token_reduction < minimum_token_reduction:
        _fail(
            f"token reduction {token_reduction:.2%} is below the required "
            f"{minimum_token_reduction:.2%}"
        )

    return BenchmarkReport(
        baseline=baseline,
        code_mode=code_mode,
        token_reduction=token_reduction,
        minimum_token_reduction=minimum_token_reduction,
        results_match=results_match,
    )
