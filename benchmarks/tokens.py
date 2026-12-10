"""Stable token counting and MCP payload normalization."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tiktoken import Encoding, get_encoding

if TYPE_CHECKING:
    from fastmcp.client.client import CallToolResult
    from mcp_types import Tool


def _canonical_json(value: object) -> str:
    """Serialize a value into stable compact JSON for token counting."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True, slots=True)
class TokenCounter:
    """Count tokens with a fixed tokenizer and canonical serialization."""

    encoding: Encoding

    @classmethod
    def cl100k_base(cls) -> TokenCounter:
        """Create a counter backed by the cl100k_base encoding."""
        return cls(get_encoding("cl100k_base"))

    def json_tokens(self, value: object) -> int:
        """Return the token count of a canonical JSON value."""
        return len(self.encoding.encode(_canonical_json(value)))

    def text_tokens(self, value: str) -> int:
        """Return the token count of plain text."""
        return len(self.encoding.encode(value))


def serialize_tools(tools: list[Tool]) -> list[dict[str, Any]]:
    """Normalize MCP tool definitions into JSON-compatible mappings."""
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]


def serialize_result(result: CallToolResult) -> dict[str, object]:
    """Normalize an MCP call result into its model-visible payload."""
    content = [
        block.model_dump(mode="json", by_alias=True, exclude_none=True) for block in result.content
    ]
    return {
        "content": content,
        "structuredContent": result.structured_content,
        "isError": result.is_error,
    }
