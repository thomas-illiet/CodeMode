# Copyright (c) 2026 Code Mode Gateway contributors
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.experimental.transforms.code_mode import CodeMode
from fastmcp.server.transforms.search import BM25SearchTransform

from code_mode_gateway.orchestration import (
    MAX_DISCOVERY_ITEMS,
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    DiscoveryLimits,
    HardenedMontySandbox,
    create_transform,
)
from code_mode_gateway.orchestration import sandbox as sandbox_module

if TYPE_CHECKING:
    from collections.abc import Callable

    from code_mode_gateway.orchestration import OrchestrationProfile


def test_create_transform_profiles() -> None:
    code = create_transform("code")
    search = create_transform("search-only")

    assert isinstance(code, CodeMode)
    assert code.max_tool_calls == 20
    assert code.wall_clock_timeout_secs == 60
    assert isinstance(code.sandbox_provider, HardenedMontySandbox)
    assert isinstance(search, BM25SearchTransform)


def test_create_transform_rejects_unknown_profile() -> None:
    with pytest.raises(AssertionError):
        create_transform(cast("OrchestrationProfile", "unknown"))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_concurrency": 0}, "max_concurrency"),
        ({"max_input_bytes": 0}, "byte limits"),
        ({"max_output_bytes": 0}, "byte limits"),
    ],
)
def test_sandbox_rejects_invalid_limits(kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        HardenedMontySandbox(**kwargs)


def test_discovery_rejects_invalid_cap() -> None:
    with pytest.raises(ValueError, match="max_items"):
        DiscoveryLimits(max_items=0)


async def test_callback_tracker_rejects_a_missing_asyncio_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = sandbox_module._CallbackTracker()  # noqa: SLF001 - test defensive invariant

    async def callback() -> None:
        return None

    wrapped = tracker.wrap(callback)
    monkeypatch.setattr(asyncio, "current_task", lambda: None)

    with pytest.raises(RuntimeError, match="no active task"):
        await wrapped()


async def test_code_mode_exposes_bounded_native_discovery() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    def make_tool(index: int) -> Callable[[], int]:
        def common_catalog_operation() -> int:
            """Return a common catalog record."""
            return index

        common_catalog_operation.__name__ = f"common_catalog_operation_{index}"
        return common_catalog_operation

    for index in range(MAX_DISCOVERY_ITEMS + 2):
        server.add_tool(make_tool(index))

    async with Client(server) as client:
        tools = await client.list_tools()
        result = await client.call_tool(
            "search",
            {"query": "common catalog", "limit": 1_000},
        )

    assert {tool.name for tool in tools} == {"search", "get_schema", "execute"}
    assert isinstance(result.data, str)
    assert result.data.startswith(f"{MAX_DISCOVERY_ITEMS} of {MAX_DISCOVERY_ITEMS + 2} tools:")


async def test_search_distinguishes_omitted_limit_from_explicit_null() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    def make_tool(index: int) -> Callable[[], int]:
        def common_catalog_operation() -> int:
            """Return a common catalog record."""
            return index

        common_catalog_operation.__name__ = f"common_catalog_operation_{index}"
        return common_catalog_operation

    for index in range(MAX_DISCOVERY_ITEMS + 2):
        server.add_tool(make_tool(index))

    async with Client(server) as client:
        omitted = await client.call_tool("search", {"query": "common catalog"})
        explicit_null = await client.call_tool(
            "search",
            {"query": "common catalog", "limit": None},
        )

    assert isinstance(omitted.data, str)
    assert omitted.data.startswith(f"5 of {MAX_DISCOVERY_ITEMS + 2} tools:")
    assert isinstance(explicit_null.data, str)
    assert explicit_null.data.startswith(
        f"{MAX_DISCOVERY_ITEMS} of {MAX_DISCOVERY_ITEMS + 2} tools:"
    )


async def test_discovery_rejects_oversized_schema_batch() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    async with Client(server) as client:
        with pytest.raises(ToolError, match="at most 10 tools"):
            await client.call_tool(
                "get_schema",
                {"tools": [f"tool_{index}" for index in range(11)]},
            )


async def test_discovery_rejects_non_integer_limit() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    async with Client(server) as client:
        with pytest.raises(ToolError, match="integer or null"):
            await client.call_tool("search", {"query": "tool", "limit": "1000"})


async def test_discovery_preserves_explicit_limit_below_cap() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    @server.tool
    def first_common_tool() -> str:
        """Return a common result."""
        return "first"

    @server.tool
    def second_common_tool() -> str:
        """Return a common result."""
        return "second"

    async with Client(server) as client:
        result = await client.call_tool(
            "search",
            {"query": "common result", "limit": 1},
        )

    assert isinstance(result.data, str)
    assert result.data.startswith("1 of 2 tools:")


async def test_code_mode_executes_a_benign_tool_chain() -> None:
    server = FastMCP(
        "test",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )

    @server.tool
    def add(left: int, right: int) -> int:
        """Add two integers."""
        return left + right

    async with Client(server) as client:
        result = await client.call_tool(
            "execute",
            {
                "code": (
                    'sum_result = await call_tool("add", {"left": 20, "right": 22})\n'
                    'return {"answer": sum_result["result"]}'
                )
            },
        )

    assert result.data == {"answer": 42}


async def test_sandbox_discards_prints_and_returns_value() -> None:
    sandbox = HardenedMontySandbox()

    result = await sandbox.run('print("discarded")\nreturn {"answer": 42}')

    assert result == {"answer": 42}


async def test_sandbox_bounds_and_discards_print_streams(
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = "private-generated-output"
    sandbox = HardenedMontySandbox(max_output_bytes=128)

    with pytest.raises(ToolError) as captured:
        await sandbox.run(f'print({marker!r} * 100)\nreturn "ok"')

    terminal = capsys.readouterr()
    assert marker not in str(captured.value)
    assert marker not in terminal.out
    assert marker not in terminal.err


async def test_sandbox_accepts_json_inputs_and_sync_host_callback() -> None:
    sandbox = HardenedMontySandbox()

    result = await sandbox.run(
        "return await double(value)",
        inputs={"value": 21},
        external_functions={"double": lambda value: value * 2},
    )

    assert result == 42


async def test_sandbox_rejects_non_json_input() -> None:
    sandbox = HardenedMontySandbox()

    with pytest.raises(ToolError, match="JSON-compatible"):
        await sandbox.run("return 1", inputs={"value": object()})


async def test_sandbox_rejects_non_finite_json_number() -> None:
    sandbox = HardenedMontySandbox()

    with pytest.raises(ToolError, match="JSON-compatible"):
        await sandbox.run("return value", inputs={"value": float("nan")})


async def test_sandbox_denies_host_filesystem_capability() -> None:
    sandbox = HardenedMontySandbox()

    with pytest.raises(ToolError, match="Permission denied"):
        await sandbox.run('import os\nreturn os.listdir("/")')


async def test_sandbox_enforces_input_and_output_sizes() -> None:
    sandbox = HardenedMontySandbox()

    with pytest.raises(ToolError, match=f"{MAX_INPUT_BYTES}-byte"):
        await sandbox.run("x" * (MAX_INPUT_BYTES + 1))

    with pytest.raises(ToolError, match=f"{MAX_OUTPUT_BYTES}-byte"):
        await sandbox.run(f'return "x" * {MAX_OUTPUT_BYTES + 1}')


async def test_sandbox_rejects_non_json_result(monkeypatch: pytest.MonkeyPatch) -> None:
    sandbox = HardenedMontySandbox()

    async def unsupported_result(**_kwargs: Any) -> object:
        return object()

    monkeypatch.setattr(sandbox, "_run_monty", unsupported_result)

    with pytest.raises(ToolError, match="JSON-compatible"):
        await sandbox.run("return 1")


async def test_sandbox_sanitizes_runtime_provenance() -> None:
    sandbox = HardenedMontySandbox()
    provenance = str(Path.cwd())
    detail = f"failure at {provenance}: " + ("x" * 1_000)

    with pytest.raises(ToolError) as captured:
        await sandbox.run(f"raise Exception({detail!r})")

    message = str(captured.value)
    assert provenance not in message
    assert "<runtime>" in message
    assert len(message) < 600


async def test_sandbox_masks_unexpected_runtime_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = HardenedMontySandbox()

    async def unexpected_failure(**_kwargs: Any) -> None:
        raise RuntimeError("private internal detail")

    monkeypatch.setattr(sandbox, "_run_monty", unexpected_failure)

    with pytest.raises(ToolError, match=r"^Sandbox execution failed\.$"):
        await sandbox.run("return 1")


async def test_sandbox_preserves_safe_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sandbox = HardenedMontySandbox()

    async def expected_failure(**_kwargs: Any) -> None:
        raise ToolError("safe client detail")

    monkeypatch.setattr(sandbox, "_run_monty", expected_failure)

    with pytest.raises(ToolError, match="safe client detail"):
        await sandbox.run("return 1")


async def test_sandbox_rejects_fifth_concurrent_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = HardenedMontySandbox(max_concurrency=4)
    started = 0
    all_started = asyncio.Event()
    release = asyncio.Event()

    async def slow_run(**_kwargs: Any) -> str:
        nonlocal started
        started += 1
        if started == 4:
            all_started.set()
        await release.wait()
        return "done"

    monkeypatch.setattr(sandbox, "_run_monty", slow_run)
    tasks = [asyncio.create_task(sandbox.run("return 1")) for _ in range(4)]
    await asyncio.wait_for(all_started.wait(), timeout=1)

    with pytest.raises(ToolError, match="capacity is exhausted"):
        await sandbox.run("return 1")

    release.set()
    assert await asyncio.gather(*tasks) == ["done"] * 4


async def test_sandbox_cancellation_cleans_up_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = HardenedMontySandbox()
    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def cancellable_run(**_kwargs: Any) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned_up.set()

    monkeypatch.setattr(sandbox, "_run_monty", cancellable_run)
    task = asyncio.create_task(sandbox.run("return 1"))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned_up.is_set()


async def test_sandbox_cancellation_stops_pending_host_callback() -> None:
    sandbox = HardenedMontySandbox()
    callback_started = asyncio.Event()
    callback_stopped = asyncio.Event()

    async def wait_for_host() -> None:
        callback_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            callback_stopped.set()

    task = asyncio.create_task(
        sandbox.run(
            "return await wait_for_host()",
            external_functions={"wait_for_host": wait_for_host},
        )
    )
    await asyncio.wait_for(callback_started.wait(), timeout=2)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert callback_stopped.is_set()
