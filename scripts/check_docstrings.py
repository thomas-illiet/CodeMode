"""Verify that every maintained Python function has inline documentation."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = ("src", "benchmarks", "migrations", "scripts")


@dataclass(frozen=True, slots=True)
class MissingDocstring:
    """Describe one function that has no docstring."""

    path: Path
    line: int
    qualified_name: str


class FunctionDocstringVisitor(ast.NodeVisitor):
    """Collect undocumented functions while retaining their qualified names."""

    def __init__(self, path: Path) -> None:
        """Initialize a visitor for one Python source file."""
        self._path = path
        self._scope: list[str] = []
        self.missing: list[MissingDocstring] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Visit class members within their class-name scope."""
        self._visit_scope(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Record and visit a synchronous function definition."""
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Record and visit an asynchronous function definition."""
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Record an undocumented function before visiting nested definitions."""
        qualified_name = ".".join((*self._scope, node.name))
        if ast.get_docstring(node, clean=False) is None:
            self.missing.append(MissingDocstring(self._path, node.lineno, qualified_name))
        self._visit_scope(node)

    def _visit_scope(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Visit a definition body while adding its name to the current scope."""
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()


def _python_files() -> Iterator[Path]:
    """Yield maintained Python files in deterministic path order."""
    for root_name in SOURCE_ROOTS:
        root = PROJECT_ROOT / root_name
        yield from sorted(root.rglob("*.py"))


def _missing_docstrings(path: Path) -> list[MissingDocstring]:
    """Return every undocumented function found in one Python file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    visitor = FunctionDocstringVisitor(path.relative_to(PROJECT_ROOT))
    visitor.visit(tree)
    return visitor.missing


def main() -> int:
    """Report undocumented functions and return a shell-friendly status code."""
    missing = [item for path in _python_files() for item in _missing_docstrings(path)]
    if not missing:
        return 0
    report = "\n".join(
        f"{item.path}:{item.line}: missing docstring for {item.qualified_name}" for item in missing
    )
    sys.stderr.write(f"{report}\n{len(missing)} undocumented function(s) found.\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
