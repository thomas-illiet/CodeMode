"""Expose administrator APIs for managed and user-owned connectors."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from starlette.exceptions import HTTPException

from code_mode_gateway.portal.api.dependencies import Administrator, AdministratorWrite
from code_mode_gateway.portal.api.private_connectors import apply_private_connector_edit
from code_mode_gateway.portal.api.schemas import (
    AdminCatalog,
    AdminUserCatalog,
    AdminUserConnector,
    CatalogDraft,
    CatalogID,
    CatalogProfile,
    ConnectorProbe,
    ConnectorUser,
    ConnectorUsers,
    CreateConnector,
    EditConnector,
    EditPrivateConnector,
)
from code_mode_gateway.portal.http import portal

router = APIRouter(prefix="/admin")
_USERS_PER_PAGE = 30


@router.get("/connectors")
async def read_catalog(request: Request, _browser: Administrator) -> AdminCatalog:
    """Return managed connector drafts and approved deployment profiles."""
    service = portal(request).connectors
    return AdminCatalog(
        items=[CatalogDraft.model_validate(item) for item in await service.admin_catalog()],
        profiles=[
            CatalogProfile.model_validate(profile) for profile in service.approved_profiles()
        ],
    )


@router.get("/user-connectors")
async def read_user_catalog(request: Request, _browser: Administrator) -> AdminUserCatalog:
    """Return the administrator inventory of user-owned connectors."""
    async with portal(request).database.transaction() as store:
        rows = await store.user_catalog_entries()
    return AdminUserCatalog(items=[AdminUserConnector.model_validate(row) for row in rows])


@router.get("/user-connectors/{connector_id}")
async def read_user_connector(
    request: Request, browser: Administrator, connector_id: CatalogID
) -> CatalogDraft:
    """Return one user-owned connector visible to an administrator."""
    entry = await portal(request).connectors.admin_user_connector(
        browser.principal.id, connector_id
    )
    return CatalogDraft.model_validate(entry)


@router.put("/user-connectors/{connector_id}")
async def edit_user_connector(
    request: Request,
    browser: AdministratorWrite,
    connector_id: CatalogID,
    body: EditPrivateConnector,
) -> CatalogDraft:
    """Update a user-owned connector as an administrator."""
    return await apply_private_connector_edit(
        request, browser.principal.id, connector_id, body, as_administrator=True
    )


@router.post("/connectors/{connector_id}/test")
async def probe_catalog_connector(
    request: Request, browser: AdministratorWrite, connector_id: CatalogID
) -> ConnectorProbe:
    """Probe a managed catalog connector and return its discovered tools."""
    probe = await portal(request).connectors.test_catalog_connector(
        browser.principal.id, connector_id
    )
    return ConnectorProbe.model_validate(probe)


@router.get("/connectors/{connector_id}/users")
async def connector_users(
    request: Request,
    _browser: Administrator,
    connector_id: CatalogID,
    q: Annotated[str, Query(max_length=120)] = "",
    page: Annotated[int, Query(ge=1, le=999_999)] = 1,
) -> ConnectorUsers:
    """Return a filtered page of accounts associated with a connector."""
    app = portal(request)
    connectors = await app.connectors.admin_catalog()
    connector = next((item for item in connectors if item.id == connector_id), None)
    if connector is None:
        raise HTTPException(404, "Catalog connector not found.")
    profile = next(
        (item for item in app.connectors.approved_profiles() if item.id == connector.profile_id),
        None,
    )
    if profile is None and connector.profile_id:
        raise HTTPException(404, "Connector profile not found.")
    globally_enabled = connector.enabled and not connector.archived
    if profile is None and globally_enabled:
        globally_enabled = connector_id in (await app.connectors.current()).enabled
    personal = (
        connector.authentication.scope == "personal"
        if connector.authentication is not None
        else profile is not None and profile.credential_mode == "personal"
    )
    async with app.database.transaction() as store:
        items, total, current = await store.connector_accounts_page(
            connector_id,
            q.strip(),
            page,
            _USERS_PER_PAGE,
            personal=personal,
            globally_enabled=globally_enabled,
        )
    return ConnectorUsers(
        items=[ConnectorUser.model_validate(item) for item in items],
        total=total,
        page=current,
        page_count=max(1, (total + _USERS_PER_PAGE - 1) // _USERS_PER_PAGE),
    )


@router.post("/connectors", status_code=201)
async def create_connector(
    request: Request, browser: AdministratorWrite, body: CreateConnector
) -> CatalogDraft:
    """Create a managed connector from explicit settings or a profile."""
    app = portal(request)
    app.reject_portal_endpoint(body.endpoint)
    connector = await app.connectors.create_connector(
        browser.principal.id,
        body.profile_id,
        endpoint=body.endpoint,
        connector_id=body.connector_id,
        namespace=body.namespace,
        label=body.label,
        description=body.description,
        icon=body.icon,
        tags=body.tags,
        allowed_tools=body.model_dump(mode="json", include={"allowed_tools"})["allowed_tools"],
        enabled=body.enabled,
        authentication=body.authentication,
        credentials=body.credentials,
    )
    return CatalogDraft.model_validate(connector)


@router.put("/connectors/{connector_id}")
async def edit_connector(
    request: Request, browser: AdministratorWrite, connector_id: CatalogID, body: EditConnector
) -> CatalogDraft:
    """Update a managed connector using optimistic revision checks."""
    app = portal(request)
    if body.connection is not None:
        app.reject_portal_endpoint(body.connection.endpoint)
    connector = await app.connectors.update_connector(
        browser.principal.id,
        connector_id,
        expected_revision=body.expected_revision,
        label=body.label,
        description=body.description,
        tags=body.tags,
        allowed_tools=body.model_dump(mode="json", include={"allowed_tools"})["allowed_tools"],
        enabled=body.enabled,
        credentials=body.credentials,
        connection=body.connection.to_change() if body.connection is not None else None,
        new_connector_id=body.new_connector_id,
        namespace=body.namespace,
        reset_access=body.reset_access is True,
        **({"icon": body.icon} if "icon" in body.model_fields_set else {}),
    )
    return CatalogDraft.model_validate(connector)


@router.delete("/connectors/{connector_id}", status_code=204)
async def delete_connector(
    request: Request,
    browser: AdministratorWrite,
    connector_id: CatalogID,
    expected_revision: Annotated[int, Query(ge=1)],
) -> Response:
    """Permanently delete a managed connector at an expected revision."""
    await portal(request).connectors.delete_connector(
        browser.principal.id, connector_id, expected_revision=expected_revision
    )
    return Response(status_code=204)
