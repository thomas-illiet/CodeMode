"""Define validated request and response models for the portal API."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from code_mode_gateway.catalog.config import ConnectorIcon
from code_mode_gateway.catalog.endpoints import MAX_ENDPOINT_LENGTH
from code_mode_gateway.catalog.published import DEFAULT_PRIVATE_TAGS, CatalogConnectionChange
from code_mode_gateway.catalog.selection import ExclusionReason
from code_mode_gateway.catalog.web_auth import CredentialInput, WebAuthMethod, WebAuthPolicy
from code_mode_gateway.persistence.accounts import PortalRole

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
CatalogID = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
ToolName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,96}$")]
ServiceAccountLoginName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$",
    ),
]


class APIInput(BaseModel):
    """Reject unknown fields in portal API request bodies."""

    model_config = ConfigDict(extra="forbid")


class AttributeResponse(BaseModel):
    """Allow response models to populate fields from object attributes."""

    model_config = ConfigDict(from_attributes=True)


class APIError(BaseModel):
    """Describe a stable public API error."""

    detail: str
    code: str | None = None


class UserView(BaseModel):
    """Describe an OIDC user or service account visible in the portal."""

    id: UUID
    display_name: str
    email: str | None
    account_type: Literal["oidc", "service_account"]
    login: str | None
    role: PortalRole
    suspended: bool
    created_at: datetime


class SessionView(BaseModel):
    """Describe the current browser session and supported login methods."""

    user: UserView | None
    csrf_token: str | None
    login_url: str = "/auth/login"
    service_account_login_enabled: bool = False


class UserPage(BaseModel):
    """Contain one page of portal users."""

    items: list[UserView]
    total: int
    page: int
    page_count: int


class RoleChange(APIInput):
    """Request a portal role change for an OIDC user."""

    role: PortalRole


class ServiceAccountLogin(APIInput):
    """Carry service-account browser login credentials."""

    login: ServiceAccountLoginName
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class ServiceAccountView(BaseModel):
    """Describe a service account without exposing its password hash."""

    id: UUID
    login: str
    display_name: str
    suspended: bool
    created_at: datetime
    password_changed_at: datetime


class ServiceAccountPage(BaseModel):
    """Contain one page of service accounts."""

    items: list[ServiceAccountView]
    total: int
    page: int
    page_count: int


class CreateServiceAccount(APIInput):
    """Request creation of a named service account."""

    login: ServiceAccountLoginName
    display_name: Label


class EditServiceAccount(APIInput):
    """Request a service-account display-name change."""

    display_name: Label


class ServiceAccountSuspension(APIInput):
    """Request suspension or reactivation of a service account."""

    suspended: StrictBool


class IssuedServiceAccount(BaseModel):
    """Return a service account with its one-time plaintext password."""

    account: ServiceAccountView
    password: Annotated[str, Field(repr=False)]


class EnabledChange(APIInput):
    """Request an explicit enabled-state change."""

    enabled: StrictBool


class PersonalTokenInput(APIInput):
    """Carry a member's secret personal connector token."""

    token: Annotated[SecretStr, Field(min_length=1, max_length=8192)]


class ConnectionTest(BaseModel):
    """Report whether a connector test succeeded."""

    ok: bool


class ConnectorViewResponse(AttributeResponse):
    """Describe a connector as visible to the current member."""

    id: str
    label: str
    globally_enabled: bool
    enabled: bool
    status: str
    credential_mode: Literal["anonymous", "configured", "personal"]
    description: str
    active_count: int | None
    tags: tuple[str, ...]
    icon: ConnectorIcon | None = None
    authentication_method: WebAuthMethod | None = None
    private_connector: bool = False


class FilterChoice(BaseModel):
    """Describe one value and label offered by a connection filter."""

    value: str
    label: str


class FilterOptions(BaseModel):
    """Group the available connection filter choices."""

    tags: list[FilterChoice]
    types: list[FilterChoice]
    statuses: list[FilterChoice]


class ConnectorFiltersResponse(BaseModel):
    """Describe the normalized filters applied to a connector list."""

    q: str
    tag: str
    type: str
    status: str


class ConnectorQuery(APIInput):
    """Accept bounded connection search and facet query parameters."""

    q: Annotated[str, Field(max_length=120)] = ""
    tag: Annotated[str, Field(max_length=40)] = ""
    type: str = ""
    status: str = ""


class ConnectorList(BaseModel):
    """Return visible connectors with normalized filters and choices."""

    items: list[ConnectorViewResponse]
    total: int
    filters: ConnectorFiltersResponse
    options: FilterOptions


class SchemaPreview(AttributeResponse):
    """Contain a bounded JSON-schema preview and truncation marker."""

    text: str
    truncated: bool


class ToolView(AttributeResponse):
    """Describe a discovered connector tool, its admission and safe metadata."""

    discovery_id: str
    name: str
    description: str
    status: Literal["available", "excluded"]
    exclusion_reasons: tuple[ExclusionReason, ...]
    redacted: bool
    input_schema: SchemaPreview | None
    output_schema: SchemaPreview | None


class ToolCatalog(BaseModel):
    """Contain one filtered page of tools for a connector."""

    connector: ConnectorViewResponse
    status: Literal["ready", "inactive", "unavailable"]
    items: list[ToolView]
    total: int
    available_total: int
    excluded_total: int
    query: str
    page: int
    page_count: int


class IssueToken(APIInput):
    """Request an MCP token with a user-facing label."""

    label: Label


class TokenView(AttributeResponse):
    """Describe MCP token metadata without exposing its secret."""

    id: UUID
    label: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class TokenList(BaseModel):
    """Return MCP tokens and ready-to-use client configuration templates."""

    items: list[TokenView]
    mcp_url: str
    opencode_v1: str
    opencode_v2: str


class IssuedToken(BaseModel):
    """Return newly issued MCP token metadata and its plaintext secret."""

    record: TokenView
    token: str


class ByName(APIInput):
    """Select one exact upstream tool name."""

    name: ToolName


class ByNames(APIInput):
    """Select a bounded collection of exact upstream tool names."""

    names: Annotated[tuple[ToolName, ...], Field(min_length=1, max_length=100)]


class ByRegex(APIInput):
    """Select upstream tool names with a bounded regular expression."""

    regex: Annotated[str, Field(min_length=1, max_length=512)]


type ToolSelector = ByName | ByNames | ByRegex
type CredentialMode = Literal["anonymous", "configured", "mtls", "personal"]

CatalogTags = Annotated[
    tuple[Annotated[str, Field(min_length=1, max_length=40)], ...], Field(max_length=12)
]


class CatalogMetadata(APIInput):
    """Carry editable display metadata and tool-selection policy."""

    label: Label
    description: Annotated[str, Field(max_length=500)] = ""
    icon: ConnectorIcon | None = None
    tags: CatalogTags = ()
    allowed_tools: Annotated[tuple[ToolSelector, ...], Field(min_length=1, max_length=100)]


class CatalogSettings(CatalogMetadata):
    """Add managed state and credentials to connector metadata."""

    enabled: StrictBool = False
    credentials: CredentialInput | None = None


class CreateConnector(CatalogSettings):
    """Request creation of a managed catalog connector."""

    endpoint: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ENDPOINT_LENGTH),
        ]
        | None
    ) = None
    profile_id: CatalogID | None = None
    connector_id: CatalogID
    namespace: CatalogID
    authentication: WebAuthPolicy | None = None

    @model_validator(mode="after")
    def endpoint_or_profile(self) -> "CreateConnector":
        """Require either an explicit endpoint or a deployment profile."""
        if self.endpoint is None and self.profile_id is None:
            raise ValueError("Enter an endpoint or select a connection profile.")
        return self


class CatalogConnectionSettings(APIInput):
    """Describe replacement endpoint, profile, and authentication settings."""

    endpoint: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ENDPOINT_LENGTH),
    ]
    use_deployment_profile: StrictBool = True
    profile_id: CatalogID | None = None
    authentication: WebAuthPolicy | None = None

    def to_change(self) -> CatalogConnectionChange:
        """Convert API connection settings into a catalog-domain change."""
        return CatalogConnectionChange(
            endpoint=self.endpoint,
            profile_id=self.profile_id,
            authentication=self.authentication,
            use_deployment_profile=self.use_deployment_profile,
        )


class EditConnector(CatalogSettings):
    """Request an optimistic update to a managed connector."""

    expected_revision: Annotated[StrictInt, Field(ge=1)]
    enabled: StrictBool
    connection: CatalogConnectionSettings | None = None
    new_connector_id: CatalogID | None = None
    namespace: CatalogID | None = None
    reset_access: StrictBool | None = None


class CreatePrivateConnector(CatalogMetadata):
    """Request creation of a user-owned private connector."""

    endpoint: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ENDPOINT_LENGTH),
    ]
    authentication: WebAuthPolicy | None = None
    tags: CatalogTags = DEFAULT_PRIVATE_TAGS


class EditPrivateConnector(CatalogMetadata):
    """Request an optimistic update to a private connector."""

    expected_revision: Annotated[StrictInt, Field(ge=1)]
    connection: CatalogConnectionSettings | None = None
    reset_access: StrictBool | None = None


class CatalogDraft(AttributeResponse):
    """Describe an editable connector definition and its revision."""

    id: str
    profile_id: str
    namespace: str
    revision: int
    label: str
    description: str
    tags: tuple[str, ...]
    allowed_tools: tuple[ToolSelector, ...]
    enabled: bool
    archived: bool
    endpoint: str | None = None
    icon: ConnectorIcon | None = None
    authentication: WebAuthPolicy | None = None


class CatalogProfile(AttributeResponse):
    """Describe an approved deployment profile available to administrators."""

    id: str
    label: str
    namespace: str
    description: str
    tags: tuple[str, ...]
    allowed_tools: tuple[ToolSelector, ...]
    credential_mode: CredentialMode
    endpoint: str
    outbound_header: str | None
    tls_material_available: bool | None


class AdminCatalog(BaseModel):
    """Return managed connector drafts and deployment profiles."""

    items: list[CatalogDraft]
    profiles: list[CatalogProfile]


class AdminUserConnector(BaseModel):
    """Describe a user-owned connector in the administrator inventory."""

    id: str
    label: str
    description: str
    tags: tuple[str, ...]
    icon: ConnectorIcon | None
    archived: bool
    enabled: bool
    owner_id: UUID
    owner_name: str | None
    owner_email: str | None


class AdminUserCatalog(BaseModel):
    """Return the administrator inventory of user-owned connectors."""

    items: list[AdminUserConnector]


class PrivateCatalog(BaseModel):
    """Return private connector drafts owned by the current member."""

    items: list[CatalogDraft]


class ConnectorUser(AttributeResponse):
    """Describe one account's effective access to a connector."""

    principal_id: UUID
    display_name: str
    account_type: Literal["oidc", "service_account"]
    login: str | None
    configured: bool
    enabled: bool
    status: str


class ConnectorUsers(BaseModel):
    """Contain one page of accounts associated with a connector."""

    items: list[ConnectorUser]
    total: int
    page: int
    page_count: int


class ConnectorProbe(AttributeResponse):
    """Report a connector probe status and discovered tool names."""

    status: Literal["ready", "unavailable", "personal"]
    tools: tuple[str, ...]
