"""Synthetic, side-effect-free tool catalog and workflows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

TOTAL_TOOLS = 100
WORKFLOW_COUNT = 10
TOOLS_PER_WORKFLOW = TOTAL_TOOLS // WORKFLOW_COUNT
SELECTED_STAGES = (1, 4, 7)

SyntheticTool = Callable[..., dict[str, int]]


@dataclass(frozen=True, slots=True)
class Workflow:
    """Describe one deterministic synthetic ledger workflow."""

    name: str
    query: str
    tool_names: tuple[str, ...]
    initial_value: int
    account: str
    priority: int


def tool_name(workflow: int, stage: int) -> str:
    """Return the stable synthetic tool name for a workflow stage."""
    return f"ledger_w{workflow:02d}_stage_{stage:02d}"


def _make_tool(workflow: int, stage: int) -> SyntheticTool:
    """Build one in-memory ledger tool for the requested stage."""
    default_multiplier = stage % 3 + 1
    default_increment = workflow + stage

    def ledger_operation(
        value: int,
        account: str,
        priority: int,
        mode: Literal["preview", "commit"],
    ) -> dict[str, int]:
        """Apply deterministic ledger arithmetic and return audit fields."""
        committed = int(mode == "commit")
        return {
            "value": value * default_multiplier + default_increment + priority,
            "workflow": workflow,
            "stage": stage,
            "account_chars": len(account),
            "committed": committed,
        }

    name = tool_name(workflow, stage)
    ledger_operation.__name__ = name
    ledger_operation.__qualname__ = name
    ledger_operation.__doc__ = (
        f"Synthetic ledger workflow w{workflow:02d}, stage {stage:02d}. "
        "Validate an account state, apply deterministic reconciliation arithmetic, "
        "and return structured audit evidence. This benign benchmark tool is in-memory "
        "only and has no network or persistent side effects."
    )
    return ledger_operation


def make_synthetic_tools() -> list[SyntheticTool]:
    """Build the complete synthetic tool catalog used by benchmarks."""
    return [
        _make_tool(workflow, stage)
        for workflow in range(WORKFLOW_COUNT)
        for stage in range(TOOLS_PER_WORKFLOW)
    ]


def make_workflows() -> tuple[Workflow, ...]:
    """Build the fixed workflow samples exercised in both benchmark modes."""
    return tuple(
        Workflow(
            name=f"ledger-workflow-{workflow:02d}",
            query=f"synthetic ledger reconciliation workflow w{workflow:02d}",
            tool_names=tuple(tool_name(workflow, stage) for stage in SELECTED_STAGES),
            initial_value=workflow + 3,
            account=f"BENCH-{workflow:04d}",
            priority=workflow % 4,
        )
        for workflow in range(WORKFLOW_COUNT)
    )
