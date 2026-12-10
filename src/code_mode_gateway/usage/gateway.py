"""Track one gateway invocation and publish its usage lifecycle."""

from __future__ import annotations

from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from anyio import CancelScope
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_request

from code_mode_gateway.usage.events import UsageOutcome
from code_mode_gateway.usage.redis_buffer import UsageUnavailable

if TYPE_CHECKING:
    from asyncio import Timeout
    from uuid import UUID

    from fastmcp import Client
    from mcp_types import CallToolResult

    from code_mode_gateway.observability.metrics import Metrics
    from code_mode_gateway.usage.events import UsageAdmission

USAGE_REQUEST_STATE = "codemode_usage"
UNAVAILABLE_TOOL_MESSAGE = "MCP usage recording is unavailable."


class UsageBuffer(Protocol):
    """Define the usage-buffer operations required by the gateway."""

    async def check(self) -> None:
        """Confirm that usage recording is currently available."""
        ...

    async def admit(self, user_id: UUID) -> UsageAdmission:
        """Record admission of a tool call for one principal."""
        ...

    async def finish(
        self, admission: UsageAdmission, outcome: UsageOutcome, duration_ms: int | None = None
    ) -> None:
        """Record the terminal outcome of an admitted tool call."""
        ...

    async def close(self) -> None:
        """Close resources owned by the usage buffer."""
        ...


@dataclass(slots=True)
class UsageRequest:
    """Share fail-closed usage state across one HTTP request."""

    failed: bool = False


def _request_state() -> UsageRequest | None:
    """Return the usage state attached to the active HTTP request."""
    try:
        request = get_http_request()
    except RuntimeError:
        return None
    return request.scope.get("state", {}).get(USAGE_REQUEST_STATE)


@dataclass(slots=True)
class InvocationUsage:
    """Coordinate usage admission, dispatch timing, and terminal recording."""

    buffer: UsageBuffer
    metrics: Metrics
    state: UsageRequest | None = field(default_factory=_request_state)
    admission: UsageAdmission | None = field(default=None, init=False)
    duration_ms: int | None = field(default=None, init=False)

    def _ensure_available(self) -> None:
        """Reject work after usage recording failed within this request."""
        if self.state is not None and self.state.failed:
            raise UsageUnavailable

    def _record_failure(self, phase: str) -> None:
        """Mark request usage as failed and increment its phase metric."""
        if self.state is not None:
            self.state.failed = True
        self.metrics.usage_redis_failures.labels(phase).inc()

    async def admit(self, user_id: UUID, upstream_timeout: Timeout) -> None:
        """Admit usage without consuming the upstream call timeout budget."""
        self._ensure_available()
        deadline = upstream_timeout.when()
        started = monotonic()
        upstream_timeout.reschedule(None)
        try:
            self.admission = await self.buffer.admit(user_id)
        except UsageUnavailable:
            self._record_failure("admit")
            raise
        finally:
            if deadline is not None:
                # Redis has its own timeout, independent of the upstream I/O budget.
                upstream_timeout.reschedule(deadline + (monotonic() - started))

    async def dispatch(
        self, client: Client, tool_name: str, arguments: dict[str, object]
    ) -> CallToolResult:
        """Dispatch an upstream tool call and capture its elapsed duration."""
        self._ensure_available()
        started = monotonic()
        try:
            return await client.call_tool_mcp(tool_name, arguments)
        finally:
            self.duration_ms = int((monotonic() - started) * 1000)

    async def finish(self, outcome: UsageOutcome) -> None:
        """Publish the terminal outcome and fail closed when recording fails."""
        if self.admission is None:
            return
        terminal = outcome if self.duration_ms is not None else UsageOutcome.NOT_DISPATCHED
        try:
            with CancelScope(shield=outcome == UsageOutcome.CANCELLED):
                await self.buffer.finish(self.admission, terminal, self.duration_ms)
        except UsageUnavailable:
            self._record_failure("finish")
            if outcome != UsageOutcome.CANCELLED:
                raise ToolError(UNAVAILABLE_TOOL_MESSAGE) from None
