"""Expose member and administrator MCP usage reports."""

from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException

from code_mode_gateway.portal.api.dependencies import Member
from code_mode_gateway.portal.http import portal
from code_mode_gateway.usage.report import UsageDays, UsageReport, UsageScope, read_usage

router = APIRouter()


@router.get("/usage")
async def usage_dashboard(
    request: Request,
    browser: Member,
    scope: UsageScope = "self",
    days: UsageDays = UsageDays.THIRTY,
) -> UsageReport:
    """Return personal or administrator-wide usage for the requested period."""
    if scope == "global" and not browser.principal.is_admin:
        raise HTTPException(403, "This page is for administrators.")
    principal_id = browser.principal.id if scope == "self" else None
    return await read_usage(portal(request).database, principal_id, days)
