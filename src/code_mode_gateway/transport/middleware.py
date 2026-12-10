"""Provide readiness, usage admission, and tool metric middleware."""

from typing import TYPE_CHECKING

from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from mcp_types import CallToolRequestParams
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from code_mode_gateway.catalog.provider import CatalogProvider
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.usage.gateway import USAGE_REQUEST_STATE, UsageRequest
from code_mode_gateway.usage.redis_buffer import UsageUnavailable

if TYPE_CHECKING:
    from starlette.types import Message

    from code_mode_gateway.catalog.access import RequestAuthority
    from code_mode_gateway.usage.gateway import UsageBuffer

_META_TOOLS = frozenset({"search", "get_schema", "execute", "search_tools", "call_tool"})


class ReadinessGate:
    """Reject MCP traffic while the approved catalog is unavailable."""

    def __init__(self, app: ASGIApp, *, catalog: CatalogProvider) -> None:
        """Wrap an ASGI application with catalog readiness checks."""
        self.app = app
        self.catalog = catalog

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Return a retryable response for MCP requests made before readiness."""
        if (
            scope["type"] == "http"
            and scope["path"].rstrip("/") == "/mcp"
            and (not await self.catalog.ensure_catalog_current() or not self.catalog.ready)
        ):
            response = JSONResponse({"status": "not_ready"}, 503, headers={"Retry-After": "30"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class UsageGate:
    """Keep usage failures sticky until the authenticated JSON response is ready."""

    def __init__(
        self, app: ASGIApp, *, usage: "UsageBuffer", authority: "RequestAuthority", metrics: Metrics
    ) -> None:
        """Configure usage admission for authenticated MCP requests."""
        self.app = app
        self.usage = usage
        self.authority = authority
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Admit an MCP request only while usage recording is available."""
        if (
            scope["type"] != "http"
            or scope["path"].rstrip("/") != "/mcp"
            or scope["method"] not in {"POST", "DELETE"}
            or self.authority.principal() is None
        ):
            await self.app(scope, receive, send)
            return

        unavailable = JSONResponse(
            {"status": "usage_unavailable"}, 502, headers={"Cache-Control": "no-store"}
        )
        try:
            await self.usage.check()
        except UsageUnavailable:
            self.metrics.usage_redis_failures.labels("check").inc()
            await unavailable(scope, receive, send)
            return

        state = UsageRequest()
        scope.setdefault("state", {})[USAGE_REQUEST_STATE] = state
        replaced = False

        async def send_result(message: "Message") -> None:
            """Replace a pending response when asynchronous usage recording failed."""
            nonlocal replaced
            if message["type"] == "http.response.start" and state.failed:
                replaced = True
                await unavailable(scope, receive, send)
            elif not replaced:
                await send(message)

        await self.app(scope, receive, send_result)


class ToolMetrics(Middleware):
    """Record outcome, latency, and concurrency for gateway tool calls."""

    def __init__(self, metrics: Metrics) -> None:
        """Store the metric collectors used for every tool invocation."""
        self.metrics = metrics

    async def on_call_tool(
        self, context: MiddlewareContext[CallToolRequestParams], call_next: CallNext
    ) -> ToolResult:
        """Measure one meta-tool or approved upstream tool invocation."""
        name = context.message.name
        operation = name if name in _META_TOOLS else "approved_tool"
        active = self.metrics.executions.track_inprogress() if name == "execute" else None
        with self.metrics.tool_latency.labels(operation).time():
            if active:
                with active:
                    return await self._record(operation, context, call_next)
            return await self._record(operation, context, call_next)

    async def _record(
        self, operation: str, context: MiddlewareContext[CallToolRequestParams], call_next: CallNext
    ) -> ToolResult:
        """Run a tool call and increment its final outcome counter."""
        outcome = "error"
        try:
            result = await call_next(context)
            outcome = "error" if result.is_error else "ok"
        finally:
            self.metrics.tool_calls.labels(operation, outcome).inc()
        return result
