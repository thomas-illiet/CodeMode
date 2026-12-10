"""Select, validate, and wrap safe read-only upstream tools."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from mcp.shared.tool_name_validation import validate_tool_name
from mcp_types import ToolAnnotations
from pydantic import TypeAdapter, ValidationError
from referencing import Registry

from code_mode_gateway.catalog.config import ToolName
from code_mode_gateway.catalog.names import MAX_PUBLIC_TOOL_NAME_LENGTH, TOOL_NAME_SEPARATOR
from code_mode_gateway.catalog.tool import ApprovedRemoteTool

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from jsonschema.protocols import Validator
    from mcp_types import Tool

    from code_mode_gateway.catalog.config import Upstream

_TOOL_NAME = TypeAdapter(ToolName)
_OPAQUE_TOKEN_LENGTH = 16

type ExclusionReason = Literal[
    "duplicate_name",
    "invalid_name",
    "not_read_only",
    "destructive",
    "not_allowlisted",
    "invalid_public_name",
    "invalid_input_schema",
    "invalid_output_schema",
    "invalid_metadata",
    "sensitive_metadata",
]


@dataclass(frozen=True)
class ValidatedTool:
    """Bundle an approved upstream tool with runtime schema validators."""

    tool: Tool
    gateway_tool: ApprovedRemoteTool
    input_validator: Validator
    output_validator: Validator | None

    @property
    def name(self) -> str:
        """Return the gateway-visible namespaced tool name."""
        return self.gateway_tool.name


@dataclass(frozen=True)
class DiscoveredTool:
    """Contain only the fields safe to display in the portal."""

    discovery_id: str
    name: str
    description: str
    input_schema: dict[str, Any] | None
    output_schema: dict[str, Any] | None = None
    exclusion_reasons: tuple[ExclusionReason, ...] = ()
    redacted: bool = False

    @property
    def status(self) -> Literal["available", "excluded"]:
        """Report whether discovery admitted this tool for use."""
        return "excluded" if self.exclusion_reasons else "available"


def _readonly_reasons(tool: Tool, name_count: int) -> list[ExclusionReason]:
    """Explain rejections common to tool inspection and runtime admission."""
    reasons: list[ExclusionReason] = []
    if name_count != 1:
        reasons.append("duplicate_name")
    try:
        _TOOL_NAME.validate_python(tool.name)
    except ValidationError:
        reasons.append("invalid_name")
    annotations = tool.annotations
    if annotations is None or annotations.read_only_hint is not True:
        reasons.append("not_read_only")
    if annotations is not None and annotations.destructive_hint is True:
        reasons.append("destructive")
    return reasons


def schema_validator(schema: dict[str, Any]) -> Validator:
    """Build a local-only JSON Schema validator after checking the schema."""
    # An empty registry permits local definitions and denies remote schema resolution.
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=Registry())


def readonly_tools(tools: Iterable[Tool]) -> list[Tool]:
    """Return uniquely named tools explicitly annotated as non-destructive reads."""
    candidates = tuple(tools)
    name_counts = Counter(tool.name for tool in candidates)
    return [tool for tool in candidates if not _readonly_reasons(tool, name_counts[tool.name])]


def contains_secret(value: object, secret: str) -> bool:
    """Return whether nested model-visible data exposes an opaque secret."""
    if isinstance(value, str):
        return value == secret or (len(secret) >= _OPAQUE_TOKEN_LENGTH and secret in value)
    if isinstance(value, dict):
        return any(
            contains_secret(key, secret) or contains_secret(item, secret)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(contains_secret(item, secret) for item in value)
    return False


def _check_schema(schema: dict[str, Any]) -> Validator | None:
    """Return a validator for a displayable and enforceable tool schema."""
    try:
        return schema_validator(schema)
    except (SchemaError, TypeError, ValueError, RecursionError):
        return None


def _build_validated_tool(
    source: Upstream,
    tool: Tool,
    name: str,
    input_validator: Validator,
    output_validator: Validator | None,
) -> ValidatedTool | None:
    """Construct the executable metadata for a tool that passed its checks."""
    try:
        gateway_tool = ApprovedRemoteTool(
            name=name,
            description=tool.description,
            parameters=tool.input_schema,
            output_schema=tool.output_schema,
            annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False),
            tags={source.namespace},
        )
    except (TypeError, ValueError):
        return None
    return ValidatedTool(tool, gateway_tool, input_validator, output_validator)


def _check_contract(
    source: Upstream, tool: Tool, name: str, reasons: list[ExclusionReason]
) -> ValidatedTool | None:
    """Check both schemas and construct a gateway tool only upon admission."""
    input_validator = _check_schema(tool.input_schema)
    output_validator = _check_schema(tool.output_schema) if tool.output_schema is not None else None
    if input_validator is None:
        reasons.append("invalid_input_schema")
    if tool.output_schema is not None and output_validator is None:
        reasons.append("invalid_output_schema")
    if tool.description is not None and not isinstance(tool.description, str):
        reasons.append("invalid_metadata")
    if reasons or input_validator is None:
        return None
    validated = _build_validated_tool(source, tool, name, input_validator, output_validator)
    if validated is None:
        reasons.append("invalid_metadata")
    return validated


def _assess_tools(
    source: Upstream,
    tools: Iterable[Tool],
    *,
    secret: str | None,
    include_excluded: bool,
) -> Iterator[tuple[int, str, Tool, list[ExclusionReason], ValidatedTool | None]]:
    """Apply the same admission policy to runtime and portal discovery."""
    candidates = tuple(tools)
    name_counts = Counter(tool.name for tool in candidates)
    for index, tool in enumerate(candidates):
        reasons = _readonly_reasons(tool, name_counts[tool.name])
        if not any(entry.matches(tool.name) for entry in source.allowed_tools):
            reasons.append("not_allowlisted")
        name = f"{source.namespace}{TOOL_NAME_SEPARATOR}{tool.name}"
        if not validate_tool_name(name).is_valid:
            reasons.append("invalid_public_name")
        if reasons and not include_excluded:
            continue
        if secret is not None and contains_secret(
            (tool.name, name, tool.description, tool.input_schema, tool.output_schema), secret
        ):
            if include_excluded:
                yield index, name, tool, [*reasons, "sensitive_metadata"], None
            continue
        validated = _check_contract(source, tool, name, reasons)
        if validated is not None or include_excluded:
            yield index, name, tool, reasons, validated


def validated_readonly_tools(
    source: Upstream, tools: Iterable[Tool], *, secret: str | None = None
) -> tuple[ValidatedTool, ...]:
    """Build gateway tools whose names, schemas, and content pass all policies."""
    return tuple(
        validated
        for *_, validated in _assess_tools(source, tools, secret=secret, include_excluded=False)
        if validated is not None
    )


def discover_tools(
    source: Upstream, tools: Iterable[Tool], *, secret: str | None = None
) -> tuple[DiscoveredTool, ...]:
    """Project the upstream catalog without making rejected tools executable."""
    discovered: list[DiscoveredTool] = []
    for index, name, tool, reasons, _ in _assess_tools(
        source, tools, secret=secret, include_excluded=True
    ):
        discovery_id = str(index)
        if "sensitive_metadata" in reasons:
            discovered.append(
                DiscoveredTool(
                    discovery_id,
                    "Hidden tool",
                    "",
                    None,
                    exclusion_reasons=tuple(reasons),
                    redacted=True,
                )
            )
            continue
        display_name = "".join(
            char if char.isprintable() else "�" for char in name[:MAX_PUBLIC_TOOL_NAME_LENGTH]
        )
        if len(name) > MAX_PUBLIC_TOOL_NAME_LENGTH:
            display_name += "…"
        discovered.append(
            DiscoveredTool(
                discovery_id=discovery_id,
                name=display_name,
                description=tool.description if isinstance(tool.description, str) else "",
                input_schema=None if "invalid_input_schema" in reasons else tool.input_schema,
                output_schema=None if "invalid_output_schema" in reasons else tool.output_schema,
                exclusion_reasons=tuple(reasons),
            )
        )
    return tuple(discovered)
