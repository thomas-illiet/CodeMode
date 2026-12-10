"""Run the benchmark with ``python -m benchmarks``."""

from __future__ import annotations

import asyncio
import sys

from benchmarks.models import BenchmarkError
from benchmarks.report import render_report
from benchmarks.runner import run_benchmark


def main() -> None:
    """Run the deterministic benchmark and print its report."""
    try:
        report = asyncio.run(run_benchmark())
    except BenchmarkError as exc:
        sys.stderr.write(f"benchmark failed: {exc}\n")
        raise SystemExit(1) from exc
    sys.stdout.write(render_report(report))


if __name__ == "__main__":
    main()
