"""Expose member APIs for connector credentials, state, and tools."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from starlette.exceptions import HTTPException

from code_mode_gateway.catalog.web_auth import CredentialInput
from code_mode_gateway.portal.api.dependencies import Member, MemberWrite
from code_mode_gateway.portal.api.schemas import (
    CatalogID,
    ConnectionTest,
    ConnectorFiltersResponse,
    ConnectorList,
    ConnectorQuery,
    ConnectorViewResponse,
    EnabledChange,
    FilterChoice,
    FilterOptions,
    PersonalTokenInput,
    ToolCatalog,
    ToolView,
)
from code_mode_gateway.portal.connection_filters import (
    STATUS_OPTIONS,
    TYPE_OPTIONS,
    connector_tag_options,
    filter_connectors,
    parse_filters,
)
from code_mode_gateway.portal.http import portal
from code_mode_gateway.portal.tool_pagination import ToolStatusFilter, paginate_tools
from code_mode_gateway.upstreams.personal import ConnectorError, ConnectorView

router = APIRouter()


def _connector_view(item: ConnectorView) -> ConnectorViewResponse:
    """Convert an internal connector view into its public API form."""
    mode = "anonymous" if item.credential_mode == "mtls" else item.credential_mode
    return ConnectorViewResponse.model_validate(asdict(item) | {"credential_mode": mode})


def _choices(items: tuple[tuple[str, str], ...]) -> list[FilterChoice]:
    """Convert filter value-label pairs into API choices."""
    return [FilterChoice(value=value, label=label) for value, label in items]


@router.get("/connections")
async def list_connections(
    request: Request,
    browser: Member,
    query: Annotated[ConnectorQuery, Query()],
) -> ConnectorList:
    """Return the member's connectors after applying normalized filters."""
    items = await portal(request).connectors.list_connectors(browser.principal.id)
    tags = connector_tag_options(items)
    filters = parse_filters(query.model_dump(), tags)
    return ConnectorList(
        items=[_connector_view(item) for item in filter_connectors(items, filters)],
        total=len(items),
        filters=ConnectorFiltersResponse(
            q=filters.q, tag=filters.tag, type=filters.credential_type, status=filters.status
        ),
        options=FilterOptions(
            tags=_choices(tags), types=_choices(TYPE_OPTIONS), statuses=_choices(STATUS_OPTIONS)
        ),
    )


@router.put("/connections/{connector_id}/token", status_code=204)
async def save_connection_token(
    request: Request, browser: MemberWrite, connector_id: CatalogID, body: PersonalTokenInput
) -> Response:
    """Save a personal bearer token for one connector."""
    await portal(request).connectors.set_token(
        browser.principal.id, connector_id, body.token.get_secret_value().strip()
    )
    return Response(status_code=204)


@router.delete("/connections/{connector_id}/token", status_code=204)
async def delete_connection_token(
    request: Request, browser: MemberWrite, connector_id: CatalogID
) -> Response:
    """Delete the member's personal connector credentials."""
    await portal(request).connectors.delete(browser.principal.id, connector_id)
    return Response(status_code=204)


@router.put("/connections/{connector_id}/credentials", status_code=204)
async def save_connection_credentials(
    request: Request, browser: MemberWrite, connector_id: CatalogID, body: CredentialInput
) -> Response:
    """Save validated structured credentials for one connector."""
    try:
        await portal(request).connectors.set_credentials(browser.principal.id, connector_id, body)
    except ConnectorError as error:
        raise HTTPException(422, str(error)) from None
    return Response(status_code=204)


@router.put("/connections/{connector_id}/state", status_code=204)
async def change_connection_state(
    request: Request, browser: MemberWrite, connector_id: CatalogID, body: EnabledChange
) -> Response:
    """Enable or disable a connector for the current member."""
    await portal(request).connectors.set_enabled(browser.principal.id, connector_id, body.enabled)
    return Response(status_code=204)


@router.post("/connections/{connector_id}/test")
async def test_connection(
    request: Request, browser: MemberWrite, connector_id: CatalogID
) -> ConnectionTest:
    """Test a member connector and audit the resulting outcome."""
    app = portal(request)
    ok = await app.connectors.test(browser.principal.id, connector_id)
    async with app.database.transaction() as store:
        await store.audit(
            browser.principal.id,
            "connector.test",
            connector_id=connector_id,
            outcome="tested" if ok else "failed",
        )
    return ConnectionTest(ok=ok)


@router.get("/connections/{connector_id}/tools")
async def list_connection_tools(  # noqa: PLR0913 - explicit FastAPI request parameters
    request: Request,
    browser: Member,
    connector_id: CatalogID,
    *,
    q: Annotated[str, Query(max_length=120)] = "",
    page: Annotated[int, Query(ge=1, le=999_999)] = 1,
    status: Annotated[ToolStatusFilter, Query()] = "all",
) -> ToolCatalog:
    """Return a bounded page of tools discovered for one connector."""
    try:
        catalog = await portal(request).connectors.list_tools(browser.principal.id, connector_id)
    except ConnectorError:
        raise HTTPException(404, "Connector not found.") from None
    query = q.strip()
    result = paginate_tools(catalog, query, page, status)
    return ToolCatalog(
        connector=_connector_view(catalog.connector),
        status=catalog.status,
        items=[ToolView.model_validate(item) for item in result.items],
        total=result.total,
        available_total=result.available_total,
        excluded_total=result.excluded_total,
        query=query,
        page=result.page,
        page_count=result.page_count,
    )
