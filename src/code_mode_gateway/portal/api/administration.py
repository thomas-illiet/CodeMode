"""Expose administrator APIs for users and service accounts."""

import secrets
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from code_mode_gateway.persistence import Principal
from code_mode_gateway.persistence.accounts import AccountNotFoundError
from code_mode_gateway.portal.api.dependencies import (
    Administrator,
    AdministratorWrite,
    require_service_account_frontend,
    user_view,
)
from code_mode_gateway.portal.api.schemas import (
    CreateServiceAccount,
    EditServiceAccount,
    IssuedServiceAccount,
    RoleChange,
    ServiceAccountPage,
    ServiceAccountSuspension,
    ServiceAccountView,
    UserPage,
)
from code_mode_gateway.portal.http import portal
from code_mode_gateway.portal.passwords import hash_password
from code_mode_gateway.usage.report import UsageDays, UsageReport, read_usage

router = APIRouter(prefix="/admin")
service_account_router = APIRouter(
    prefix="/service-accounts",
    dependencies=[Depends(require_service_account_frontend)],
)
_USERS_PER_PAGE = 30
_SERVICE_ACCOUNTS_PER_PAGE = 30


def _service_account_view(record: tuple[Principal, datetime]) -> ServiceAccountView:
    """Convert a service-account record into its API representation."""
    principal, password_changed_at = record
    return ServiceAccountView(
        id=principal.id,
        login=principal.subject,
        display_name=principal.display_name or principal.subject,
        suspended=principal.suspended_at is not None,
        created_at=principal.created_at,
        password_changed_at=password_changed_at,
    )


@router.get("/users")
async def list_users(
    request: Request,
    _browser: Administrator,
    q: Annotated[str, Query(max_length=120)] = "",
    page: Annotated[int, Query(ge=1, le=999_999)] = 1,
) -> UserPage:
    """Return a filtered page of OIDC portal users."""
    async with portal(request).database.transaction() as store:
        items, total, current = await store.list_principals_page(q.strip(), page, _USERS_PER_PAGE)
    return UserPage(
        items=[user_view(item) for item in items],
        total=total,
        page=current,
        page_count=max(1, (total + _USERS_PER_PAGE - 1) // _USERS_PER_PAGE),
    )


@router.get("/users/{principal_id}/usage")
async def read_user_usage(
    request: Request,
    _browser: Administrator,
    principal_id: UUID,
    days: UsageDays = UsageDays.THIRTY,
) -> UsageReport:
    """Return usage statistics for one OIDC user."""
    database = portal(request).database
    async with database.transaction() as store:
        principal = await store.get_principal(principal_id)
        if principal is None or principal.account_type != "oidc":
            raise AccountNotFoundError("Account not found.")
    return await read_usage(database, principal_id, days)


@router.patch("/users/{principal_id}/role", status_code=204)
async def change_role(
    request: Request, browser: AdministratorWrite, principal_id: UUID, body: RoleChange
) -> Response:
    """Change an OIDC user's portal role and audit the action."""
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        if await store.change_principal_role(actor, principal_id, body.role):
            event = "admin.account.promote" if body.role == "admin" else "admin.account.demote"
            await store.audit(actor, event, target_principal_id=principal_id)
    return Response(status_code=204)


@router.delete("/users/{principal_id}", status_code=204)
async def delete_user(
    request: Request, browser: AdministratorWrite, principal_id: UUID
) -> Response:
    """Permanently delete an OIDC user and audit the action."""
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        await store.delete_principal(actor, principal_id)
        await store.audit(actor, "admin.account.delete")
    return Response(status_code=204)


@service_account_router.get("")
async def list_service_accounts(
    request: Request,
    _browser: Administrator,
    q: Annotated[str, Query(max_length=120)] = "",
    page: Annotated[int, Query(ge=1, le=999_999)] = 1,
) -> ServiceAccountPage:
    """Return a filtered page of service accounts."""
    async with portal(request).database.transaction() as store:
        items, total, current = await store.list_service_accounts_page(
            q.strip(), page, _SERVICE_ACCOUNTS_PER_PAGE
        )
    return ServiceAccountPage(
        items=[_service_account_view(item) for item in items],
        total=total,
        page=current,
        page_count=max(1, (total + _SERVICE_ACCOUNTS_PER_PAGE - 1) // _SERVICE_ACCOUNTS_PER_PAGE),
    )


@service_account_router.post("", status_code=201)
async def create_service_account(
    request: Request,
    browser: AdministratorWrite,
    body: CreateServiceAccount,
) -> IssuedServiceAccount:
    """Create a service account and return its one-time password."""
    password = secrets.token_urlsafe(32)
    password_hash = await hash_password(password)
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        record = await store.create_service_account(
            actor,
            body.login,
            body.display_name,
            password_hash,
        )
        await store.audit(
            actor,
            "admin.service_account.create",
            target_principal_id=record[0].id,
        )
    return IssuedServiceAccount(account=_service_account_view(record), password=password)


@service_account_router.patch("/{principal_id}")
async def edit_service_account(
    request: Request,
    browser: AdministratorWrite,
    principal_id: UUID,
    body: EditServiceAccount,
) -> ServiceAccountView:
    """Update a service account's display name."""
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        record = await store.update_service_account(actor, principal_id, body.display_name)
        await store.audit(
            actor,
            "admin.service_account.update",
            target_principal_id=principal_id,
        )
    return _service_account_view(record)


@service_account_router.delete("/{principal_id}", status_code=204)
async def delete_service_account(
    request: Request,
    browser: AdministratorWrite,
    principal_id: UUID,
) -> Response:
    """Permanently delete a service account and audit the action."""
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        await store.delete_service_account(actor, principal_id)
        await store.audit(actor, "admin.service_account.delete")
    return Response(status_code=204)


@service_account_router.post("/{principal_id}/password")
async def rotate_service_account_password(
    request: Request,
    browser: AdministratorWrite,
    principal_id: UUID,
) -> IssuedServiceAccount:
    """Rotate a service account password and return it once."""
    password = secrets.token_urlsafe(32)
    password_hash = await hash_password(password)
    actor = browser.principal.id
    async with portal(request).database.transaction() as store:
        record = await store.rotate_service_account_password(actor, principal_id, password_hash)
        await store.audit(
            actor,
            "admin.service_account.password.rotate",
            target_principal_id=principal_id,
        )
    return IssuedServiceAccount(account=_service_account_view(record), password=password)


@service_account_router.put("/{principal_id}/suspension", status_code=204)
async def set_service_account_suspension(
    request: Request,
    browser: AdministratorWrite,
    principal_id: UUID,
    body: ServiceAccountSuspension,
) -> Response:
    """Suspend or reactivate a service account."""
    actor = browser.principal.id
    action = (
        "admin.service_account.suspend" if body.suspended else "admin.service_account.reactivate"
    )
    async with portal(request).database.transaction() as store:
        await store.set_service_account_suspended(actor, principal_id, body.suspended)
        await store.audit(
            actor,
            action,
            target_principal_id=principal_id,
        )
    return Response(status_code=204)


@service_account_router.get("/{principal_id}/usage")
async def read_service_account_usage(
    request: Request,
    _browser: Administrator,
    principal_id: UUID,
    days: UsageDays = UsageDays.THIRTY,
) -> UsageReport:
    """Return usage statistics for one service account."""
    database = portal(request).database
    async with database.transaction() as store:
        if await store.get_service_account(principal_id) is None:
            raise AccountNotFoundError("Account not found.")
    return await read_usage(database, principal_id, days)


router.include_router(service_account_router)
