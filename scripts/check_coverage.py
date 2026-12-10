"""Enforce explicit line and branch coverage budgets from coverage.py JSON."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class CoverageRate:
    """Store covered and measurable item counts for one metric."""

    covered: int
    total: int

    @property
    def percent(self) -> float:
        """Return the percentage covered, treating an empty metric as complete."""
        return 100.0 if self.total == 0 else 100 * self.covered / self.total


def _arguments() -> argparse.Namespace:
    """Parse coverage policy thresholds from command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--line", type=float, default=80.0)
    parser.add_argument("--branch", type=float)
    parser.add_argument("--per-file-line", type=float)
    return parser.parse_args()


def _rate(summary: dict[str, Any], metric: str) -> CoverageRate:
    """Extract a line or branch rate from a coverage.py summary object."""
    if metric == "line":
        return CoverageRate(int(summary["covered_lines"]), int(summary["num_statements"]))
    return CoverageRate(int(summary["covered_branches"]), int(summary["num_branches"]))


def _failure(label: str, rate: CoverageRate, minimum: float) -> str | None:
    """Describe a failed threshold or return ``None`` when it passes."""
    if rate.percent >= minimum:
        return None
    return f"{label}: {rate.percent:.2f}% is below {minimum:.2f}%"


def _load(path: Path) -> dict[str, Any]:
    """Load and validate the top-level shape of a coverage.py JSON report."""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("totals"), dict):
        raise TypeError("invalid coverage JSON report")
    return payload


def main() -> int:
    """Evaluate the configured coverage policy and report every violation."""
    options = _arguments()
    report = _load(options.report)
    failures: list[str] = []
    totals = report["totals"]
    line_rate = _rate(totals, "line")
    if failure := _failure("total line coverage", line_rate, options.line):
        failures.append(failure)
    if options.branch is not None:
        branch_rate = _rate(totals, "branch")
        if failure := _failure("total branch coverage", branch_rate, options.branch):
            failures.append(failure)
    if options.per_file_line is not None:
        files = report.get("files")
        if not isinstance(files, dict):
            raise ValueError("coverage JSON report has no file details")
        for filename, details in sorted(files.items()):
            if not isinstance(details, dict) or not isinstance(details.get("summary"), dict):
                raise TypeError(f"invalid coverage entry for {filename}")
            rate = _rate(details["summary"], "line")
            if failure := _failure(str(filename), rate, options.per_file_line):
                failures.append(failure)
    if failures:
        sys.stderr.write("\n".join(failures) + "\n")
        return 1
    branch = _rate(totals, "branch")
    sys.stdout.write(
        f"Line coverage: {line_rate.percent:.2f}%; branch coverage: {branch.percent:.2f}%\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
