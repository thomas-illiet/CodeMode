"""Inspect approved read-only tools exposed by an MCP endpoint."""

import argparse
import asyncio
import sys
from pathlib import Path

from code_mode_gateway.catalog.config import ApprovedTool, Upstream, load_manifest
from code_mode_gateway.catalog.selection import readonly_tools
from code_mode_gateway.upstreams.client import connect


async def inspect(url: str, names: list[str]) -> int:
    """Inspect an anonymous endpoint and print eligible tool names."""
    source = Upstream(
        id="inspect",
        url=url,
        namespace="inspect",
        # URL-only inspection does not apply the gateway's allowlist.
        allowed_tools=(ApprovedTool(name="inspect"),),
    )
    return await inspect_source(source, names)


async def inspect_source(source: Upstream, names: list[str], token: str | None = None) -> int:
    """Inspect one configured source and return a command exit status."""
    client_context = connect(source, token=token) if token is not None else connect(source)
    async with asyncio.timeout(source.timeout_seconds), client_context as client:
        eligible = {tool.name for tool in readonly_tools(await client.list_tools())}
    if missing := set(names) - eligible:
        sys.stderr.write(f"Requested read-only tools unavailable: {', '.join(sorted(missing))}\n")
        return 1
    for name in names or sorted(eligible):
        sys.stdout.write(f"{name}\n")
    return 0


def main() -> None:
    """Parse catalog inspection arguments and report sanitized failures."""
    parser = argparse.ArgumentParser(description="List eligible read-only MCP tool names.")
    parser.add_argument("url", help="Fixed Streamable HTTP MCP endpoint")
    parser.add_argument("names", nargs="*", metavar="TOOL", help="Filter by exact tool name.")
    parser.add_argument(
        "--manifest", type=Path, help="Treat URL as an upstream ID in this manifest"
    )
    parser.add_argument(
        "--token-file",
        "--bearer-file",
        type=Path,
        help="Read a personal upstream token from a file",
    )
    args = parser.parse_intermixed_args()
    try:
        if args.manifest:
            manifest = load_manifest(args.manifest)
            source = next(item for item in manifest.upstreams if item.id == args.url)
            if args.token_file and not source.is_personal:
                parser.error("--token-file is only allowed for personal upstreams.")
            token = (
                args.token_file.read_text(encoding="utf-8").removesuffix("\n")
                if args.token_file
                else None
            )
            if source.is_personal and not token:
                parser.error("This upstream requires --token-file.")
            result = asyncio.run(inspect_source(source, args.names, token))
        else:
            if args.token_file:
                parser.error("--token-file requires --manifest and an approved upstream ID.")
            result = asyncio.run(inspect(args.url, args.names))
    except Exception:  # noqa: BLE001 - sanitize remote diagnostics
        parser.exit(1, "Unable to inspect the MCP catalog. Check the endpoint and transport.\n")
    raise SystemExit(result)


if __name__ == "__main__":
    main()
