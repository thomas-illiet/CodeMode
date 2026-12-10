"""Adapt approved upstream MCP tools to safe gateway tool results."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.base import RawStructuredToolResult
from jsonschema.protocols import Validator
from mcp_types import CallToolResult, TextContent
from pydantic import PrivateAttr

MAX_UPSTREAM_RESULT_BYTES = 1024 * 1024


class ApprovedRemoteTool(Tool):
    """Validate calls and normalize results for one approved remote tool."""

    _invoke: Callable[[dict[str, Any]], Awaitable[CallToolResult]] = PrivateAttr()
    _input_validator: Validator = PrivateAttr()
    _output_validator: Validator | None = PrivateAttr(default=None)

    def bind(
        self,
        invoke: Callable[[dict[str, Any]], Awaitable[CallToolResult]],
        *,
        input_validator: Validator,
        output_validator: Validator | None,
    ) -> None:
        """Bind the upstream invoker and approved input and output validators."""
        self._invoke = invoke
        self._input_validator = input_validator
        self._output_validator = output_validator

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        """Validate arguments, invoke the upstream, and convert its result."""
        try:
            valid_input = self._input_validator.is_valid(arguments)
        except Exception:  # noqa: BLE001 - normalize schema engine failures at the tool boundary
            raise ToolError("The approved input schema could not be validated.") from None
        if not valid_input:
            raise ToolError("Invalid arguments. Check the tool schema and try again.")
        result = await self._invoke(arguments)
        return self._convert(result)

    def _convert(self, result: CallToolResult) -> ToolResult:
        """Validate and normalize an upstream result into a gateway response."""
        if result.is_error:
            raise ToolError("The upstream tool could not complete the request.")
        raw_json = result.model_dump_json(exclude_none=True)
        if len(raw_json.encode()) > MAX_UPSTREAM_RESULT_BYTES:
            raise ToolError("Upstream result is too large. Narrow the selection or use pagination.")

        value = result.structured_content
        if self._output_validator is not None:
            try:
                has_value = "structured_content" in result.model_fields_set
                valid_output = has_value and self._output_validator.is_valid(value)
            except Exception:  # noqa: BLE001 - do not send upstream schema internals
                valid_output = False
            if not valid_output:
                raise ToolError("The upstream result did not match its approved output schema.")

        if isinstance(value, dict):
            return ToolResult(
                content=[TextContent(type="text", text=json.dumps(value, ensure_ascii=False))],
                structured_content=value,
            )
        if self._output_validator is not None and value is not None:
            return RawStructuredToolResult(
                content=[TextContent(type="text", text=json.dumps(value, ensure_ascii=False))],
                structured_content=value,
            )
        text_content = []
        for block in result.content:
            if not isinstance(block, TextContent):
                raise ToolError("The upstream result must contain structured data or text.")
            text_content.append(TextContent(type="text", text=block.text))
        return ToolResult(content=text_content)
