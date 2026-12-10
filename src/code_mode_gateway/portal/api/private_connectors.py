"""Expose member APIs for user-owned private connectors."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from code_mode_gateway.catalog.published import CatalogNotFoundError
from code_mode_gateway.portal.api.dependencies import Member, MemberWrite
from code_mode_gateway.portal.api.schemas import (
    CatalogDraft,
    CatalogID,
    ConnectorProbe,
    CreatePrivateConnector,
    EditPrivateConnector,
    PrivateCatalog,
)
from code_mode_gateway.portal.http import portal

router = APIRouter(prefix="/private-connectors")


@router.get("")
async def list_private_connectors(request: Request, browser: Member) -> PrivateCatalog:
    """Return every private connector owned by the current member."""
    entries = await portal(request).connectors.private_catalog(browser.principal.id)
    return PrivateCatalog(items=[CatalogDraft.model_validate(entry) for entry in entries])


@router.get("/{connector_id}")
async def read_private_connector(
    request: Request, browser: Member, connector_id: CatalogID
) -> CatalogDraft:
    """Return one private connector owned by the current member."""
    entries = await portal(request).connectors.private_catalog(browser.principal.id)
    entry = next((entry for entry in entries if entry.id == connector_id), None)
    if entry is None:
        raise CatalogNotFoundError("Connector not found.")
    return CatalogDraft.model_validate(entry)


@router.post("", status_code=201)
async def create_private_connector(
    request: Request, browser: MemberWrite, body: CreatePrivateConnector
) -> CatalogDraft:
    """Create a private connector owned by the current member."""
    app = portal(request)
    app.reject_portal_endpoint(body.endpoint)
    entry = await app.connectors.create_private_connector(
        browser.principal.id,
        endpoint=body.endpoint,
        label=body.label,
        description=body.description,
        icon=body.icon,
        tags=body.tags,
        allowed_tools=body.model_dump(mode="json", include={"allowed_tools"})["allowed_tools"],
        authentication=body.authentication,
    )
    return CatalogDraft.model_validate(entry)


@router.put("/{connector_id}")
async def edit_private_connector(
    request: Request, browser: MemberWrite, connector_id: CatalogID, body: EditPrivateConnector
) -> CatalogDraft:
    """Update a private connector owned by the current member."""
    return await apply_private_connector_edit(request, browser.principal.id, connector_id, body)


async def apply_private_connector_edit(
    request: Request,
    actor_id: UUID,
    connector_id: str,
    body: EditPrivateConnector,
    *,
    as_administrator: bool = False,
) -> CatalogDraft:
    """Apply an owner or administrator edit to a private connector."""
    app = portal(request)
    if body.connection is not None:
        app.reject_portal_endpoint(body.connection.endpoint)
    entry = await app.connectors.update_private_connector(
        actor_id,
        connector_id,
        expected_revision=body.expected_revision,
        label=body.label,
        description=body.description,
        tags=body.tags,
        allowed_tools=body.model_dump(mode="json", include={"allowed_tools"})["allowed_tools"],
        connection=body.connection.to_change() if body.connection is not None else None,
        reset_access=body.reset_access is True,
        as_administrator=as_administrator,
        **({"icon": body.icon} if "icon" in body.model_fields_set else {}),
    )
    return CatalogDraft.model_validate(entry)


@router.post("/{connector_id}/test")
async def probe_private_connector(
    request: Request, browser: MemberWrite, connector_id: CatalogID
) -> ConnectorProbe:
    """Probe a private connector and return its discovered tools."""
    result = await portal(request).connectors.test_private_connector(
        browser.principal.id, connector_id
    )
    return ConnectorProbe.model_validate(result)


@router.delete("/{connector_id}", status_code=204)
async def delete_private_connector(
    request: Request,
    browser: MemberWrite,
    connector_id: CatalogID,
    expected_revision: Annotated[int, Query(ge=1)],
) -> Response:
    """Permanently delete a private connector at an expected revision."""
    await portal(request).connectors.delete_private_connector(
        browser.principal.id, connector_id, expected_revision=expected_revision
    )
    return Response(status_code=204)
