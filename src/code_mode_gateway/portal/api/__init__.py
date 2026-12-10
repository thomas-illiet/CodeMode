"""Assemble the versioned portal API and its domain-error responses."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware import Middleware
from starlette.responses import JSONResponse

from code_mode_gateway.catalog.published import (
    CatalogAccessResetRequired,
    CatalogAuthenticationError,
    CatalogConflictError,
    CatalogEndpointError,
    CatalogIdentifierConflictError,
    CatalogNotFoundError,
    CatalogValidationError,
)
from code_mode_gateway.persistence import SecretUnavailableError
from code_mode_gateway.persistence.accounts import (
    AccountConflictError,
    AccountForbiddenError,
    AccountNotFoundError,
)
from code_mode_gateway.portal.api import (
    administration,
    catalog,
    connectors,
    private_connectors,
    session_tokens,
    usage,
)
from code_mode_gateway.portal.api.boundary import APIBoundary
from code_mode_gateway.portal.api.schemas import APIError
from code_mode_gateway.portal.http import Portal
from code_mode_gateway.upstreams.personal import ConnectorError

_ERRORS: dict[type[Exception], tuple[int, str]] = {
    RequestValidationError: (422, "The request is invalid."),
    AccountForbiddenError: (403, "This action requires an administrator."),
    AccountNotFoundError: (404, "Account not found."),
    CatalogConflictError: (409, "The catalog has changed. Reload and try again."),
    CatalogIdentifierConflictError: (
        409,
        "That MCP ID or tool namespace is reserved. Choose another.",
    ),
    CatalogNotFoundError: (404, "Catalog connector or profile not found."),
    CatalogValidationError: (422, "This connector configuration is invalid."),
    ConnectorError: (422, "The connector action could not be completed."),
}


async def api_error(_request: Request, error: Exception) -> JSONResponse:
    """Map a domain or infrastructure exception to a stable API response."""
    if isinstance(error, CatalogAccessResetRequired):
        return JSONResponse(
            {
                "code": "catalog_access_reset_required",
                "detail": "Confirm that existing connections and credentials will be reset.",
            },
            status_code=409,
        )
    if isinstance(error, AccountConflictError):
        return JSONResponse({"detail": str(error)}, status_code=409)
    if isinstance(error, CatalogEndpointError):
        return JSONResponse({"code": error.issue.value, "detail": str(error)}, status_code=422)
    if isinstance(error, CatalogAuthenticationError):
        return JSONResponse({"detail": str(error)}, status_code=422)
    status, detail = _ERRORS.get(type(error), (503, "The portal is temporarily unavailable."))
    return JSONResponse({"detail": detail}, status_code=status)


def build_api(services: Portal | None = None) -> FastAPI:
    """Build the portal API and optionally attach its runtime services."""
    app = FastAPI(
        title="Code Mode Portal API",
        version="1.0.0",
        servers=[{"url": "/api/v1"}],
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        middleware=[Middleware(APIBoundary)],
        responses={
            code: {"model": APIError} for code in (400, 401, 403, 404, 409, 413, 415, 422, 500, 503)
        },
    )
    for error in (
        RequestValidationError,
        AccountForbiddenError,
        AccountNotFoundError,
        AccountConflictError,
        CatalogAccessResetRequired,
        CatalogAuthenticationError,
        CatalogNotFoundError,
        CatalogConflictError,
        CatalogEndpointError,
        CatalogIdentifierConflictError,
        CatalogValidationError,
        ConnectorError,
        SQLAlchemyError,
        SecretUnavailableError,
    ):
        app.add_exception_handler(error, api_error)
    if services is not None:
        app.state.portal = services
    for module in (session_tokens, connectors, private_connectors, catalog, administration, usage):
        app.include_router(module.router)
    return app
