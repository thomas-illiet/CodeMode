"""Deterministic token-efficiency benchmark for the Code Mode gateway."""

from benchmarks.models import BenchmarkReport
from benchmarks.runner import MINIMUM_TOKEN_REDUCTION, run_benchmark

__all__ = ["MINIMUM_TOKEN_REDUCTION", "BenchmarkReport", "run_benchmark"]
