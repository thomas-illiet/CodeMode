# Copyright (c) 2026 Code Mode Gateway contributors
"""Factory for the supported token-reduction transforms."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, assert_never

from fastmcp.experimental.transforms.code_mode import CodeMode, GetSchemas, Search
from fastmcp.server.transforms.search import BM25SearchTransform

from code_mode_gateway.orchestration.limits import MAX_DISCOVERY_ITEMS
from code_mode_gateway.orchestration.sandbox import HardenedMontySandbox

if TYPE_CHECKING:
    from fastmcp.server.transforms.catalog import CatalogTransform

OrchestrationProfile = Literal["code", "search-only"]

MAX_TOOL_CALLS = 20
WALL_CLOCK_TIMEOUT_SECONDS = 60.0

EXECUTE_DESCRIPTION = """Chain calls to discovered tools in one bounded Python block.
Only `await call_tool(tool_name, params)` is provided by the host. No host filesystem,
network, or process capabilities are granted. Prints are discarded; return one
JSON-compatible final result. At most 20 tool calls are allowed per execution.
"""


def create_transform(profile: OrchestrationProfile) -> CatalogTransform:
    """Create the native FastMCP transform for an orchestration profile.

    Add :class:`DiscoveryLimits` to the server middleware when using ``code``;
    the native ``Search`` limit is otherwise caller-overridable.
    """
    match profile:
        case "code":
            return CodeMode(
                sandbox_provider=HardenedMontySandbox(),
                discovery_tools=[
                    Search(
                        default_detail="brief",
                        default_limit=5,
                    ),
                    GetSchemas(default_detail="detailed"),
                ],
                execute_description=EXECUTE_DESCRIPTION,
                max_tool_calls=MAX_TOOL_CALLS,
                wall_clock_timeout_secs=WALL_CLOCK_TIMEOUT_SECONDS,
            )
        case "search-only":
            return BM25SearchTransform(max_results=MAX_DISCOVERY_ITEMS)
        case _ as unreachable:
            assert_never(unreachable)


__all__ = [
    "MAX_TOOL_CALLS",
    "WALL_CLOCK_TIMEOUT_SECONDS",
    "OrchestrationProfile",
    "create_transform",
]
