"""Provide authentication, authorization, CSRF, and view dependencies."""

from typing import Annotated

from fastapi import Depends, Header, Request
from starlette.exceptions import HTTPException

from code_mode_gateway.persistence import Principal
from code_mode_gateway.portal.api.schemas import UserView
from code_mode_gateway.portal.http import Browser, portal, require_browser
from code_mode_gateway.portal.security import matches, require_same_origin


def service_account_login_enabled(request: Request) -> bool:
    """Return whether the deployed frontend supports service-account login."""
    return portal(request).settings.portal_frontend_dir is not None


def require_service_account_frontend(request: Request) -> None:
    """Hide service-account routes when no compatible frontend is deployed."""
    if not service_account_login_enabled(request):
        raise HTTPException(404, "Not found.")


def require_service_account_login(request: Request) -> None:
    """Require a same-origin JSON request to the service-account login route."""
    require_service_account_frontend(request)
    require_same_origin(request, portal(request).settings)
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "The request must use application/json.")


async def admin_reader(request: Request) -> Browser:
    """Require an authenticated administrator for a read operation."""
    return await require_browser(request, admin=True)


def _require_csrf(request: Request, browser: Browser, token: str | None) -> None:
    """Require a same-origin request carrying the session CSRF token."""
    require_same_origin(request, portal(request).settings)
    if token is None or not matches(token, browser.session.csrf_digest):
        raise HTTPException(403, "The request has expired. Reload the page.")


async def member_writer(
    request: Request,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Browser:
    """Require an authenticated member with a valid write token."""
    browser = await require_browser(request)
    _require_csrf(request, browser, csrf_token)
    return browser


async def admin_writer(
    request: Request,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Browser:
    """Require an administrator with a valid write token."""
    browser = await admin_reader(request)
    _require_csrf(request, browser, csrf_token)
    return browser


Member = Annotated[Browser, Depends(require_browser)]
MemberWrite = Annotated[Browser, Depends(member_writer)]
Administrator = Annotated[Browser, Depends(admin_reader)]
AdministratorWrite = Annotated[Browser, Depends(admin_writer)]


def user_view(principal: Principal) -> UserView:
    """Convert a persistence principal into its public API representation."""
    return UserView(
        id=principal.id,
        display_name=principal.display_name or principal.subject,
        email=principal.email,
        account_type=principal.account_type,
        login=principal.subject if principal.account_type == "service_account" else None,
        role="admin" if principal.is_admin else "user",
        suspended=principal.suspended_at is not None,
        created_at=principal.created_at,
    )
