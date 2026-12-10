"""Create bounded, serializable pages from an upstream tool catalog."""

from __future__ import annotations

from dataclasses import dataclass
from json import JSONEncoder
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from code_mode_gateway.catalog.selection import DiscoveredTool, ExclusionReason
    from code_mode_gateway.upstreams.personal import ConnectorCatalog

_PAGE_SIZE = 12
_DESCRIPTION_LIMIT = 2_000
_JSON_LIMIT = 6_000
_ENCODER = JSONEncoder(ensure_ascii=False, indent=2)

type ToolStatusFilter = Literal["available", "excluded", "all"]


@dataclass(frozen=True)
class JsonPreview:
    """Represent a size-bounded JSON schema preview."""

    text: str
    truncated: bool = False


@dataclass(frozen=True)
class ToolPreview:
    """Represent the safe tool fields exposed by the portal API."""

    discovery_id: str
    name: str
    description: str
    status: Literal["available", "excluded"]
    exclusion_reasons: tuple[ExclusionReason, ...]
    redacted: bool
    input_schema: JsonPreview | None
    output_schema: JsonPreview | None


@dataclass(frozen=True)
class ToolPage:
    """Represent one deterministic page of matching tools."""

    items: list[ToolPreview]
    total: int
    available_total: int
    excluded_total: int
    page: int
    page_count: int


def _json_preview(value: object) -> JsonPreview:
    """Serialize a schema without allowing an unbounded response payload."""
    remaining = _JSON_LIMIT
    parts: list[str] = []
    try:
        for chunk in _ENCODER.iterencode(value):
            if len(chunk) > remaining:
                parts.append(chunk[:remaining])
                return JsonPreview("".join(parts), truncated=True)
            parts.append(chunk)
            remaining -= len(chunk)
    except (TypeError, ValueError, RecursionError):
        return JsonPreview("Preview unavailable.")
    return JsonPreview("".join(parts))


def _tool_preview(tool: DiscoveredTool) -> ToolPreview:
    """Convert one connector tool into a bounded API representation."""
    description = tool.description[:_DESCRIPTION_LIMIT]
    if len(tool.description) > _DESCRIPTION_LIMIT:
        description += "…"
    return ToolPreview(
        discovery_id=tool.discovery_id,
        name=tool.name,
        description=description,
        status=tool.status,
        exclusion_reasons=tool.exclusion_reasons,
        redacted=tool.redacted,
        input_schema=_json_preview(tool.input_schema) if tool.input_schema is not None else None,
        output_schema=_json_preview(tool.output_schema) if tool.output_schema is not None else None,
    )


def paginate_tools(
    catalog: ConnectorCatalog,
    query: str,
    requested_page: int,
    status: ToolStatusFilter = "all",
) -> ToolPage:
    """Filter and paginate a connector catalog with stable name ordering."""
    needle = query.casefold()
    searched = [
        tool
        for tool in catalog.tools
        if needle in tool.name.casefold()
        or needle in tool.description[:_DESCRIPTION_LIMIT].casefold()
    ]
    available = sum(tool.status == "available" for tool in searched)
    matching = sorted(
        searched if status == "all" else (tool for tool in searched if tool.status == status),
        key=lambda tool: (tool.name.casefold(), tool.name),
    )
    count = len(matching)
    page_count = max(1, (count + _PAGE_SIZE - 1) // _PAGE_SIZE)
    current = min(requested_page, page_count)
    offset = (current - 1) * _PAGE_SIZE
    return ToolPage(
        items=[_tool_preview(tool) for tool in matching[offset : offset + _PAGE_SIZE]],
        total=count,
        available_total=available,
        excluded_total=len(searched) - available,
        page=current,
        page_count=page_count,
    )
