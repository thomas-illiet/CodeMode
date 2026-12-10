# Copyright (c) 2026 Code Mode Gateway contributors
"""Hardened execution of LLM-generated orchestration code."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import sys
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any

import anyio
from fastmcp.exceptions import ToolError
from fastmcp.experimental.transforms.code_mode import SandboxProvider
from pydantic_monty import AsyncMonty, CollectStreams, MontyError, ResourceLimits

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

LOGGER = logging.getLogger(__name__)

MAX_CONCURRENT_EXECUTIONS = 4
MAX_INPUT_BYTES = 32 * 1024
MAX_OUTPUT_BYTES = 16 * 1024
MAX_SAFE_ERROR_CHARS = 512

DEFAULT_RESOURCE_LIMITS: ResourceLimits = {
    "max_feed_duration_secs": 10.0,
    "max_memory": 50 * 1024 * 1024,
    "max_recursion_depth": 100,
}


def _resolve_monty_binary() -> Path:
    """Return the Monty worker installed in the active virtual environment."""
    candidate = Path(sys.prefix) / "bin" / "monty"
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        msg = "The Monty sandbox worker is not installed in the active environment."
        raise RuntimeError(msg)
    return candidate.resolve()


def _payload_size(value: object) -> int:
    """Return the UTF-8 wire-size estimate for a sandbox input or result."""
    try:
        encoded = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        msg = "Sandbox data must be JSON-compatible."
        raise ToolError(msg) from exc
    return len(encoded)


def _safe_monty_message(exc: MontyError) -> str:
    """Keep generated-code errors actionable without exposing runtime paths."""
    detail = " ".join(str(exc).split())
    for path in {str(Path.cwd()), str(Path(sys.prefix))}:
        detail = detail.replace(path, "<runtime>")
    if len(detail) > MAX_SAFE_ERROR_CHARS:
        detail = f"{detail[: MAX_SAFE_ERROR_CHARS - 3]}..."
    return detail or "Sandbox execution failed."


class _CallbackTracker:
    """Track host callbacks so cancellation cannot orphan their tasks."""

    def __init__(self) -> None:
        """Initialize an empty callback task registry."""
        self.finished = False
        self.pending: set[asyncio.Task[Any]] = set()

    def wrap(self, callback: Callable[..., Any]) -> Callable[..., Any]:
        """Wrap a host callback so its active task can be cancelled safely."""

        async def wrapped(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            """Run the callback while tracking its current asyncio task."""
            if self.finished:
                raise asyncio.CancelledError
            task = asyncio.current_task()
            if task is None:
                msg = "Sandbox callback has no active task."
                raise RuntimeError(msg)
            self.pending.add(task)
            try:
                result = callback(*args, **kwargs)
                if inspect.isawaitable(result):
                    return await result
                return result
            finally:
                self.pending.discard(task)

        return wrapped

    async def close(self) -> None:
        """Prevent new callbacks and cancel every callback still running."""
        self.finished = True
        callbacks = tuple(self.pending)
        for task in callbacks:
            task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*callbacks, return_exceptions=True)


class HardenedMontySandbox(SandboxProvider):
    """Run generated Python in Monty with fail-fast enterprise limits.

    Monty receives no OS policy, filesystem mount, or external modules. The
    only host functions it can call are those explicitly supplied by FastMCP
    (normally ``call_tool``). Standard output and error are consumed and
    discarded so generated prints never enter the MCP response or server logs.
    """

    def __init__(
        self,
        *,
        binary_path: Path | None = None,
        resource_limits: ResourceLimits | None = None,
        max_concurrency: int = MAX_CONCURRENT_EXECUTIONS,
        max_input_bytes: int = MAX_INPUT_BYTES,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
    ) -> None:
        """Configure the worker, resource limits, and admission bounds."""
        if max_concurrency < 1:
            msg = "max_concurrency must be positive"
            raise ValueError(msg)
        if max_input_bytes < 1 or max_output_bytes < 1:
            msg = "sandbox byte limits must be positive"
            raise ValueError(msg)

        self.binary_path = (binary_path or _resolve_monty_binary()).resolve()
        self.resource_limits = (
            DEFAULT_RESOURCE_LIMITS.copy() if resource_limits is None else resource_limits
        )
        self.max_concurrency = max_concurrency
        self.max_input_bytes = max_input_bytes
        self.max_output_bytes = max_output_bytes

        self._active = 0
        self._active_lock = Lock()

    def _enter(self) -> None:
        """Reserve one sandbox execution slot or reject excess work."""
        with self._active_lock:
            if self._active >= self.max_concurrency:
                msg = "Sandbox capacity is exhausted; retry after an in-flight execution finishes."
                raise ToolError(msg)
            self._active += 1

    def _leave(self) -> None:
        """Release one previously reserved sandbox execution slot."""
        with self._active_lock:
            self._active -= 1

    async def run(
        self,
        code: str,
        *,
        inputs: dict[str, Any] | None = None,
        external_functions: dict[str, Callable[..., Any]] | None = None,
    ) -> Any:  # noqa: ANN401
        """Execute generated code under byte, resource, and concurrency limits."""
        input_size = len(code.encode("utf-8"))
        if inputs:
            input_size += _payload_size(inputs)
        if input_size > self.max_input_bytes:
            msg = f"Sandbox input exceeds the {self.max_input_bytes}-byte limit."
            raise ToolError(msg)

        self._enter()
        tracker = _CallbackTracker()
        callbacks = {
            name: tracker.wrap(callback) for name, callback in (external_functions or {}).items()
        }
        future = asyncio.ensure_future(
            self._run_monty(
                code=code,
                inputs=inputs,
                external_functions=callbacks,
            )
        )
        try:
            result = await future
        except asyncio.CancelledError:
            future.cancel()
            raise
        except ToolError:
            raise
        except MontyError as exc:
            msg = f"Sandbox execution failed: {_safe_monty_message(exc)}"
            raise ToolError(msg) from exc
        except Exception as exc:
            LOGGER.exception("Unexpected Monty sandbox failure")
            msg = "Sandbox execution failed."
            raise ToolError(msg) from exc
        else:
            if _payload_size(result) > self.max_output_bytes:
                msg = f"Sandbox result exceeds the {self.max_output_bytes}-byte limit."
                raise ToolError(msg)
            return result
        finally:
            future.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(future, return_exceptions=True)
                await tracker.close()
            self._leave()

    async def _run_monty(
        self,
        *,
        code: str,
        inputs: Mapping[str, Any] | None,
        external_functions: Mapping[str, Callable[..., Any]] | None,
    ) -> Any:  # noqa: ANN401
        """Run generated code in a single isolated Monty worker session."""
        print_collector = CollectStreams(max_bytes=self.max_output_bytes)
        async with (
            AsyncMonty(
                binary_path=str(self.binary_path),
                min_processes=1,
                max_processes=1,
            ) as pool,
            pool.checkout(
                limits=self.resource_limits,
                os_policy=None,
                external_modules=None,
            ) as session,
        ):
            return await session.feed_run(
                code,
                inputs=dict(inputs) if inputs else None,
                external_lookup=dict(external_functions) if external_functions else None,
                print_callback=print_collector,
                mount=None,
                cwd=None,
                os=None,
            )


__all__ = [
    "DEFAULT_RESOURCE_LIMITS",
    "MAX_CONCURRENT_EXECUTIONS",
    "MAX_INPUT_BYTES",
    "MAX_OUTPUT_BYTES",
    "HardenedMontySandbox",
]
