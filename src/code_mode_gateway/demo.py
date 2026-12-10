"""Serve deterministic MCP demos for inventory, support, and tool filtering."""

import argparse
import ssl
from typing import Literal

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse

type Demo = Literal["inventory", "support", "tool-filter"]


class Asset(BaseModel):
    """Represent a synthetic inventory asset."""

    asset_id: str
    kind: str
    ticket_id: str


class Ticket(BaseModel):
    """Represent a synthetic support ticket."""

    ticket_id: str
    status: Literal["open", "closed"]
    summary: str


def get_asset(asset_id: str) -> Asset:
    """Read a synthetic inventory asset and its associated support ticket ID."""
    if asset_id != "asset-001":
        raise ToolError("Unknown asset ID.")
    return Asset(asset_id=asset_id, kind="laptop", ticket_id="SUP-101")


def get_ticket(ticket_id: str) -> Ticket:
    """Read the status and summary of a synthetic support ticket."""
    if ticket_id != "SUP-101":
        raise ToolError("Unknown ticket ID.")
    return Ticket(ticket_id=ticket_id, status="open", summary="Replace the travel charger.")


def list_asset_kinds() -> list[str]:
    """List the kinds of equipment in the synthetic inventory."""
    return ["laptop", "monitor"]


def build_demo(domain: Demo) -> FastMCP:
    """Build the selected synthetic MCP upstream and health route."""
    server = FastMCP(f"Demo {domain}", mask_error_details=True, strict_input_validation=True)
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False)
    if domain in {"inventory", "tool-filter"}:
        server.tool(get_asset, annotations=annotations)
    if domain in {"support", "tool-filter"}:
        server.tool(get_ticket, annotations=annotations)
    if domain == "tool-filter":
        server.tool(list_asset_kinds, annotations=annotations)

    @server.custom_route("/health/live", methods=["GET"])
    async def live(_request: Request) -> JSONResponse:
        """Report that the synthetic upstream is alive."""
        return JSONResponse({"status": "live"})

    return server


def main() -> None:
    """Parse demo options and serve the selected upstream."""
    parser = argparse.ArgumentParser(description="Start a synthetic MCP upstream.")
    parser.add_argument("domain", choices=("inventory", "support", "tool-filter"))
    parser.add_argument(
        "--mtls", action="store_true", help="Require a verified demo client certificate."
    )
    args = parser.parse_args()
    app = build_demo(args.domain).http_app(stateless_http=True)
    if args.mtls:
        uvicorn.run(
            app,
            host="0.0.0.0",  # noqa: S104 - Compose only
            port=8443,
            access_log=False,
            ssl_certfile="/demo-upstream-server-tls/server.pem",
            ssl_keyfile="/demo-upstream-server-tls/server.key",
            ssl_ca_certs="/demo-upstream-server-tls/client-ca.pem",
            ssl_cert_reqs=ssl.CERT_REQUIRED,
        )
    else:
        uvicorn.run(app, host="0.0.0.0", port=8080, access_log=False)  # noqa: S104 - Compose only


if __name__ == "__main__":
    main()
