# Copyright (c) 2026 Code Mode Gateway contributors
"""Request limits for Code Mode discovery tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext

if TYPE_CHECKING:
    from fastmcp.tools import ToolResult
    from mcp_types import CallToolRequestParams

MAX_DISCOVERY_ITEMS = 10


class DiscoveryLimits(Middleware):
    """Enforce a hard result/schema cap on Code Mode discovery calls.

    ``Search(default_limit=...)`` is only a default: callers can override it.
    This middleware clamps the public ``search`` tool to the configured cap and
    rejects oversized ``get_schema`` batches before they reach the transform.
    """

    def __init__(
        self,
        *,
        max_items: int = MAX_DISCOVERY_ITEMS,
        search_tool_name: str = "search",
        schema_tool_name: str = "get_schema",
    ) -> None:
        """Configure discovery tool names and the maximum returned item count."""
        if max_items < 1:
            msg = "max_items must be positive"
            raise ValueError(msg)
        self.max_items = max_items
        self.search_tool_name = search_tool_name
        self.schema_tool_name = schema_tool_name

    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Clamp search limits and reject oversized schema requests."""
        message = context.message
        arguments: dict[str, Any] = dict(message.arguments or {})

        if message.name == self.search_tool_name:
            if "limit" in arguments:
                limit = arguments["limit"]
                if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool)):
                    msg = "Search limit must be an integer or null."
                    raise ToolError(msg)
                if limit is None or limit > self.max_items:
                    arguments["limit"] = self.max_items
        elif message.name == self.schema_tool_name:
            tools = arguments.get("tools")
            if isinstance(tools, list) and len(tools) > self.max_items:
                msg = f"Schema discovery accepts at most {self.max_items} tools per call."
                raise ToolError(msg)
        else:
            return await call_next(context)

        if arguments == (message.arguments or {}):
            return await call_next(context)
        updated = message.model_copy(update={"arguments": arguments})
        return await call_next(context.copy(message=updated))


__all__ = ["MAX_DISCOVERY_ITEMS", "DiscoveryLimits"]
