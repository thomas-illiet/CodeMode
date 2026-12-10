"""Assemble the portal API, OIDC endpoints, health checks, and Vue SPA."""

from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from code_mode_gateway.persistence import SecretUnavailableError
from code_mode_gateway.portal import login
from code_mode_gateway.portal.api import build_api
from code_mode_gateway.portal.http import Portal, portal
from code_mode_gateway.portal.security import SecurityHeaders


async def liveness(_request: Request) -> Response:
    """Report that the portal process can serve requests."""
    return JSONResponse({"status": "ok"})


async def readiness(request: Request) -> Response:
    """Report whether the portal can reach its persistence dependency."""
    try:
        await portal(request).database.check()
    except (SQLAlchemyError, OSError, RuntimeError):
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ready"})


async def http_error(_request: Request, exception: Exception) -> Response:
    """Return a payload-safe JSON response for HTTP and internal errors."""
    if not isinstance(exception, HTTPException):
        return JSONResponse(
            {"detail": "An internal error occurred."}, status_code=HTTPStatus.INTERNAL_SERVER_ERROR
        )
    return JSONResponse({"detail": exception.detail}, status_code=exception.status_code)


async def unavailable(_request: Request, _exception: Exception) -> Response:
    """Hide infrastructure diagnostics behind a stable unavailable response."""
    return JSONResponse(
        {"detail": "The portal is temporarily unavailable."},
        status_code=HTTPStatus.SERVICE_UNAVAILABLE,
    )


def _frontend_routes(directory: Path | None) -> list[BaseRoute]:
    """Build static routes for a compiled Vue distribution when configured."""
    if directory is None:
        return []
    index = directory / "index.html"
    if not index.is_file():
        raise ValueError("The configured portal frontend has no index.html.")

    async def frontend(_request: Request) -> Response:
        """Serve the SPA entry point for client-side routes."""
        return FileResponse(index, media_type="text/html")

    paths = (
        "/",
        "/connexions",
        "/connexions/{connector_id}/outils",
        "/acces-mcp",
        "/usage",
        "/administration",
        "/administration/{section:path}",
    )
    return [
        Mount("/assets", app=StaticFiles(directory=directory / "assets")),
        *(Route(path, frontend) for path in paths),
    ]


def build_app(services: Portal) -> Starlette:
    """Create the complete same-origin portal application."""
    host = urlsplit(services.settings.origin).hostname
    allowed_hosts = [host] if host else []
    if services.settings.portal_demo:
        allowed_hosts.extend(("localhost", "127.0.0.1"))
    app = Starlette(
        routes=[
            Mount("/api/v1", app=build_api(services)),
            *login.routes,
            Route("/health/live", liveness),
            Route("/health/ready", readiness),
            *_frontend_routes(services.settings.portal_frontend_dir),
        ],
        middleware=[
            Middleware(SecurityHeaders, secure=services.settings.secure_cookies),
            Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts, www_redirect=False),
        ],
        exception_handlers={
            HTTPException: http_error,
            SQLAlchemyError: unavailable,
            SecretUnavailableError: unavailable,
        },
    )
    app.state.portal = services
    return app
