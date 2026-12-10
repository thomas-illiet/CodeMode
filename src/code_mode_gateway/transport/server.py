"""Build the FastMCP server and its managed HTTP application."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastmcp import FastMCP
from fastmcp.server.http import StarletteWithLifespan
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from code_mode_gateway.catalog.provider import CatalogProvider
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.orchestration import DiscoveryLimits, create_transform
from code_mode_gateway.transport.auth import GatewayAuthority, GatewayIdentityMiddleware
from code_mode_gateway.transport.middleware import ReadinessGate, ToolMetrics, UsageGate
from code_mode_gateway.transport.settings import Profile, Settings

if TYPE_CHECKING:
    from code_mode_gateway.usage.gateway import UsageBuffer


def build_server(
    profile: Profile,
    catalog: CatalogProvider,
    metrics: Metrics,
    *,
    authority: GatewayAuthority | None = None,
    usage: "UsageBuffer | None" = None,
) -> FastMCP:
    """Build a profile-specific FastMCP server with managed dependencies."""

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncGenerator[None]:
        """Close usage and database resources when the server stops."""
        try:
            yield
        finally:
            try:
                if usage is not None:
                    await usage.close()
            finally:
                if authority is not None:
                    await authority.database.close()

    return FastMCP(
        "Code Mode Gateway",
        providers=[catalog],
        transforms=[create_transform(profile)],
        middleware=[ToolMetrics(metrics), DiscoveryLimits()],
        auth=authority if authority is not None and authority.trusted_source is None else None,
        lifespan=lifespan,
        mask_error_details=True,
        strict_input_validation=True,
    )


def build_app(
    settings: Settings,
    catalog: CatalogProvider,
    metrics: Metrics,
    *,
    authority: GatewayAuthority | None = None,
    usage: "UsageBuffer | None" = None,
) -> StarletteWithLifespan:
    """Build the gateway HTTP application with health and metric routes."""
    middleware = [Middleware(ReadinessGate, catalog=catalog)]
    if usage is not None:
        if authority is None:
            raise ValueError("MCP usage recording requires managed identities.")
        middleware.insert(
            0, Middleware(UsageGate, usage=usage, authority=authority, metrics=metrics)
        )
    server = build_server(settings.profile, catalog, metrics, authority=authority, usage=usage)

    @server.custom_route("/health/live", methods=["GET"])
    async def live(_request: Request) -> JSONResponse:
        """Report that the gateway process is alive."""
        return JSONResponse({"status": "live"})

    @server.custom_route("/health/ready", methods=["GET"])
    async def ready(_request: Request) -> JSONResponse:
        """Report database and catalog readiness without exposing details."""
        if authority is not None:
            try:
                await authority.database.check()
            except Exception:  # noqa: BLE001 - readiness reports no infrastructure detail
                return JSONResponse({"status": "not_ready"}, 503)
        return (
            JSONResponse({"status": "ready"})
            if await catalog.ensure_catalog_current() and catalog.ready
            else JSONResponse({"status": "not_ready"}, 503)
        )

    @server.custom_route("/metrics", methods=["GET"])
    async def prometheus(_request: Request) -> Response:
        """Expose the gateway's Prometheus registry."""
        return Response(
            generate_latest(metrics.registry), headers={"Content-Type": CONTENT_TYPE_LATEST}
        )

    app = server.http_app(
        path="/mcp",
        json_response=usage is not None,
        stateless_http=True,
        host_origin_protection=True,
        allowed_hosts=settings.allowed_hosts,
        allowed_origins=settings.allowed_origins,
        middleware=middleware,
    )
    if authority is not None:
        app.add_middleware(GatewayIdentityMiddleware, authority=authority)
    return app
