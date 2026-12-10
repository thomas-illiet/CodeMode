# Copyright (c) 2026 Code Mode Gateway contributors
"""Token-efficient, bounded orchestration for the FastMCP gateway.

Typical server configuration::

    FastMCP(
        "Code Mode Gateway",
        transforms=[create_transform("code")],
        middleware=[DiscoveryLimits()],
    )
"""

from code_mode_gateway.orchestration.factory import (
    MAX_TOOL_CALLS,
    WALL_CLOCK_TIMEOUT_SECONDS,
    OrchestrationProfile,
    create_transform,
)
from code_mode_gateway.orchestration.limits import (
    MAX_DISCOVERY_ITEMS,
    DiscoveryLimits,
)
from code_mode_gateway.orchestration.sandbox import (
    DEFAULT_RESOURCE_LIMITS,
    MAX_CONCURRENT_EXECUTIONS,
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    HardenedMontySandbox,
)

__all__ = [
    "DEFAULT_RESOURCE_LIMITS",
    "MAX_CONCURRENT_EXECUTIONS",
    "MAX_DISCOVERY_ITEMS",
    "MAX_INPUT_BYTES",
    "MAX_OUTPUT_BYTES",
    "MAX_TOOL_CALLS",
    "WALL_CLOCK_TIMEOUT_SECONDS",
    "DiscoveryLimits",
    "HardenedMontySandbox",
    "OrchestrationProfile",
    "create_transform",
]
