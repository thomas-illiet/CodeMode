"""Manage validated connector definitions in the persistent published catalog."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from code_mode_gateway.catalog.config import Upstream
from code_mode_gateway.catalog.endpoints import endpoint_origin
from code_mode_gateway.catalog.web_auth import (
    CredentialInputError,
    WebAuthPolicy,
    credential_payload,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from code_mode_gateway.catalog.config import ConnectorIcon, CredentialMode, Manifest
    from code_mode_gateway.catalog.web_auth import CredentialInput
    from code_mode_gateway.persistence import Database, Store
    from code_mode_gateway.persistence.models import CatalogDefinition, Connector

type ToolSelector = dict[str, str | list[str]]

DEFAULT_PRIVATE_TAGS = ("personal",)


class CatalogValidationError(ValueError):
    """The submitted connector metadata or profile is invalid."""


class CatalogEndpointIssue(StrEnum):
    """Enumerate user-facing reasons an MCP endpoint is rejected."""

    INVALID = "invalid_mcp_endpoint"
    ORIGIN_NOT_APPROVED = "endpoint_origin_not_approved"
    PROFILE_MISMATCH = "endpoint_profile_mismatch"
    PROFILE_REQUIRED = "endpoint_profile_required"
    PROFILE_NOT_APPROVED = "endpoint_profile_not_approved"
    PORTAL = "portal_url_is_not_mcp"


_ENDPOINT_DETAILS = {
    CatalogEndpointIssue.INVALID: (
        "Enter the full MCP server URL, starting with http:// or https://. "
        "Leave out credentials, query parameters, and fragments."
    ),
    CatalogEndpointIssue.ORIGIN_NOT_APPROVED: (
        "This MCP server address is not approved. "
        "Use an approved address or ask your platform administrator to allow it."
    ),
    CatalogEndpointIssue.PROFILE_MISMATCH: "The endpoint does not match the selected profile.",
    CatalogEndpointIssue.PROFILE_REQUIRED: "Choose a connection profile for this endpoint.",
    CatalogEndpointIssue.PROFILE_NOT_APPROVED: "The selected connection profile is not approved.",
    CatalogEndpointIssue.PORTAL: (
        "This is the Code Mode portal URL. Enter the URL of the MCP server to connect to."
    ),
}


class CatalogEndpointError(CatalogValidationError):
    """The submitted endpoint or its deployment profile is not approved."""

    def __init__(self, issue: CatalogEndpointIssue) -> None:
        """Initialize the error from a stable endpoint rejection reason."""
        super().__init__(_ENDPOINT_DETAILS[issue])
        self.issue = issue


class CatalogAuthenticationError(CatalogValidationError):
    """The submitted portal authentication or credentials do not match deployment policy."""


class CatalogConflictError(ValueError):
    """The connector changed after it was read."""


class CatalogAccessResetRequired(ValueError):  # noqa: N818 - a confirmation state
    """A change to the connector identity requires confirmation before access is cleared."""


class CatalogIdentifierConflictError(CatalogConflictError):
    """The requested connector ID or namespace is reserved."""


class CatalogNotFoundError(ValueError):
    """The connector does not exist in the published catalog."""


@dataclass(frozen=True)
class CatalogConnectionChange:
    """Describe a requested endpoint, profile, and authentication change."""

    endpoint: str
    profile_id: str | None = None
    authentication: WebAuthPolicy | None = None
    use_deployment_profile: bool = True


@dataclass(frozen=True)
class CatalogProfileView:
    """Expose non-secret approved deployment profile metadata."""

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


@dataclass(frozen=True)
class CatalogConnectorDraft:
    """Represent an editable connector definition and publication state."""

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
    icon: str | None = None
    authentication: WebAuthPolicy | None = None


@dataclass(frozen=True)
class CatalogSnapshot:
    """Capture valid sources, revisions, and enabled connector IDs."""

    sources: dict[str, Upstream]
    revisions: dict[str, int]
    enabled: frozenset[str]

    @property
    def stamp(self) -> tuple[tuple[str, int, bool], ...]:
        """Return a stable revision and enablement stamp for change detection."""
        return tuple(
            (connector_id, revision, connector_id in self.enabled)
            for connector_id, revision in sorted(self.revisions.items())
        )

    def active_revision(self, connector_id: str) -> int | None:
        """Return a connector revision only when the connector is enabled."""
        return self.revisions.get(connector_id) if connector_id in self.enabled else None


class _IconUpdate(Enum):
    """Distinguish an unchanged icon from an explicit null icon."""

    UNCHANGED = "unchanged"


def _profile_identity(source: Upstream) -> str:
    """Hash security-sensitive source settings into a stable profile identity."""
    auth = source.auth
    tls = source.tls
    protected = (
        source.remote_url,
        source.adapter,
        source.credential_mode,
        auth.header.lower() if auth is not None else None,
        auth.value if auth is not None else None,
        str(auth.token_file) if auth is not None and auth.token_file is not None else None,
        tls.model_dump(mode="json") if tls is not None else None,
    )
    identity = (
        (*protected, source.web_auth.model_dump(mode="json"))
        if source.web_auth is not None
        else protected
    )
    if source.owner_id is not None:
        identity = (*identity, str(source.owner_id))
    return sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def _shared_payload(policy: WebAuthPolicy | None, credentials: CredentialInput) -> dict[str, str]:
    """Validate and return credential material for a shared connector policy."""
    if policy is None or policy.scope != "shared":
        raise CatalogAuthenticationError("This MCP does not accept shared credentials.")
    try:
        return credential_payload(policy, credentials)
    except CredentialInputError as exc:
        raise CatalogAuthenticationError(str(exc)) from None


def _metadata(source: Upstream) -> dict[str, object]:
    """Return mutable presentation and tool metadata for persistence."""
    return {
        "label": source.label or source.id,
        "description": source.description,
        "icon": source.icon,
        "tags": list(source.tags),
        "allowed_tools": [tool.model_dump(mode="json") for tool in source.allowed_tools],
    }


def _definition_values(source: Upstream, profile: Upstream | None) -> dict[str, object]:
    """Build persistent definition values for a source and optional profile."""
    authentication = source.web_auth
    return _metadata(source) | {
        "profile_id": profile.id if profile is not None else "",
        "profile_identity": _profile_identity(source),
        "custom_endpoint": source.url if profile is None else None,
        "authentication": (
            authentication.model_dump(mode="json") if authentication is not None else None
        ),
        "namespace": source.namespace,
    }


def _profile_view(source: Upstream) -> CatalogProfileView:
    """Build a non-secret profile view including TLS material availability."""
    tls = source.tls
    readable = None
    if tls is not None:
        readable = all(
            path.is_file() and os.access(path, os.R_OK)
            for path in (tls.client_cert_file, tls.client_key_file, tls.ca_file)
            if path is not None
        )
    return CatalogProfileView(
        source.id,
        source.label or source.id,
        source.namespace,
        source.description,
        source.tags,
        tuple(tool.model_dump(mode="json") for tool in source.allowed_tools),
        source.credential_mode,
        source.url,
        source.auth.header if source.auth is not None else None,
        readable,
    )


def _validate_definition(fields: dict[str, object]) -> Upstream:
    """Validate connector definition fields and normalize validation failures."""
    try:
        return Upstream.model_validate(fields)
    except ValidationError:
        raise CatalogValidationError("Invalid connector metadata or tool selectors.") from None


def _define(profile: Upstream, fields: dict[str, object]) -> Upstream:
    """Apply editable metadata to an immutable approved deployment profile."""
    protected: dict[str, object] = {
        "url": profile.url,
        "adapter": profile.adapter,
        "tls": profile.tls,
        "web_auth": profile.web_auth,
        "required": profile.required,
        "timeout_seconds": profile.timeout_seconds,
    }
    if profile.auth is not None:
        protected["auth"] = profile.auth
    return _validate_definition(fields | protected)


def _row_fields(row: CatalogDefinition) -> dict[str, object]:
    """Extract editable source fields from a persistent catalog row."""
    return {
        "id": row.connector_id,
        "namespace": row.namespace,
        "label": row.label,
        "description": row.description,
        "icon": row.icon,
        "tags": row.tags,
        "allowed_tools": row.allowed_tools,
    }


def _edited_managed_mtls(row: CatalogDefinition, proposed: Upstream) -> bool:
    """Return whether managed mTLS metadata changed and requires access reset."""
    if row.authentication is None or row.authentication.get("method") != "mtls":
        return False
    fields = _metadata(proposed) | {"id": proposed.id, "namespace": proposed.namespace}
    return fields != _row_fields(row)


def _revise_metadata(row: CatalogDefinition, proposed: Upstream) -> None:
    """Apply safe metadata changes and advance a definition revision."""
    row.label = proposed.label or proposed.id
    row.description = proposed.description
    row.icon = proposed.icon
    row.tags = list(proposed.tags)
    row.allowed_tools = [tool.model_dump(mode="json") for tool in proposed.allowed_tools]
    row.namespace = proposed.namespace
    row.revision += 1


def _assert_revision(
    row: CatalogDefinition, revision: int, *, allow_archived: bool = False
) -> None:
    """Reject stale or disallowed archived catalog revisions."""
    if row.revision != revision or (row.archived and not allow_archived):
        raise CatalogConflictError("This connector changed. Reload and retry.")


class PublishedCatalog:
    """Validate, publish, revise, archive, and delete connector definitions."""

    def __init__(self, database: Database, manifest: Manifest) -> None:
        """Configure persistence and immutable deployment approval boundaries."""
        self._database = database
        self._profiles = {source.id: source for source in manifest.upstreams}
        self._identities = {source.id: _profile_identity(source) for source in manifest.upstreams}
        self._custom_origins = frozenset(
            endpoint_origin(origin, origin_only=True) for origin in manifest.custom_endpoint_origins
        )
        self._oauth_origins = frozenset(
            endpoint_origin(origin, origin_only=True) for origin in manifest.oauth_token_origins
        )

    def approved_profiles(self) -> tuple[CatalogProfileView, ...]:
        """Return every approved deployment profile without secret values."""
        return tuple(_profile_view(source) for source in self._profiles.values())

    def _find_profile(self, endpoint: str | None, profile_id: str | None) -> Upstream | None:
        """Resolve an approved profile while validating endpoint consistency."""
        if profile_id is not None:
            profile = self._profiles.get(profile_id)
            if profile is None:
                raise CatalogEndpointError(CatalogEndpointIssue.PROFILE_NOT_APPROVED)
            if endpoint is not None and endpoint != profile.url:
                try:
                    endpoint_origin(endpoint)
                except ValueError:
                    raise CatalogEndpointError(CatalogEndpointIssue.INVALID) from None
                raise CatalogEndpointError(CatalogEndpointIssue.PROFILE_MISMATCH)
            return profile
        if endpoint is None:
            raise CatalogEndpointError(CatalogEndpointIssue.INVALID)
        matches = [profile for profile in self._profiles.values() if profile.url == endpoint]
        if len(matches) > 1:
            raise CatalogEndpointError(CatalogEndpointIssue.PROFILE_REQUIRED)
        return matches[0] if matches else None

    def _custom_source(
        self,
        endpoint: str,
        fields: dict[str, object],
        authentication: WebAuthPolicy | None = None,
    ) -> Upstream:
        """Validate a custom source against endpoint and OAuth origin allowlists."""
        try:
            origin = endpoint_origin(endpoint)
        except ValueError:
            raise CatalogEndpointError(CatalogEndpointIssue.INVALID) from None
        if origin not in self._custom_origins:
            raise CatalogEndpointError(CatalogEndpointIssue.ORIGIN_NOT_APPROVED)
        if authentication is not None:
            if authentication.method == "mtls" and origin[0] != "https":
                raise CatalogAuthenticationError("An mTLS MCP requires an HTTPS endpoint.")
            oauth_endpoint = authentication.token_url or authentication.discovery_url
            if (
                oauth_endpoint is not None
                and endpoint_origin(oauth_endpoint) not in self._oauth_origins
            ):
                raise CatalogAuthenticationError("The OAuth endpoint origin is not approved.")
        return _validate_definition(
            fields | {"url": endpoint, "required": False, "web_auth": authentication}
        )

    def _matching_profile(self, row: CatalogDefinition) -> Upstream | None:
        """Return the unchanged approved profile referenced by a catalog row."""
        if self._identities.get(row.profile_id) != row.profile_identity:
            return None
        return self._profiles.get(row.profile_id)

    def _definition_source(
        self, row: CatalogDefinition, owner_id: UUID | None = None
    ) -> Upstream | None:
        """Reconstruct a valid source from a persistent catalog definition."""
        if row.custom_endpoint is not None:
            try:
                authentication = (
                    WebAuthPolicy.model_validate(row.authentication)
                    if row.authentication is not None
                    else None
                )
                source = self._custom_source(
                    row.custom_endpoint, _row_fields(row) | {"owner_id": owner_id}, authentication
                )
            except (CatalogValidationError, ValidationError):
                return None
            return source if _profile_identity(source) == row.profile_identity else None
        if owner_id is not None:
            return None
        profile = self._matching_profile(row)
        return _define(profile, _row_fields(row)) if profile is not None else None

    def _draft(self, row: CatalogDefinition, connector: Connector) -> CatalogConnectorDraft:
        """Build an editable draft from a definition and connector state."""
        profile = self._matching_profile(row)
        return CatalogConnectorDraft(
            row.connector_id,
            row.profile_id,
            row.namespace,
            row.revision,
            row.label,
            row.description,
            tuple(row.tags),
            tuple(row.allowed_tools),
            connector.enabled,
            row.archived,
            endpoint=profile.url if profile is not None else row.custom_endpoint,
            icon=row.icon,
            authentication=(
                WebAuthPolicy.model_validate(row.authentication)
                if row.authentication is not None
                else None
            ),
        )

    async def bootstrap(self) -> None:
        """Seed approved manifest profiles without overwriting existing definitions."""
        async with self._database.transaction() as store:
            for source in sorted(self._profiles.values(), key=lambda profile: profile.id):
                await store.insert_catalog_definition(
                    source.id,
                    _metadata(source)
                    | {
                        "profile_id": source.id,
                        "profile_identity": self._identities[source.id],
                        "namespace": source.namespace,
                    },
                    enabled=True,
                    seed=True,
                )

    async def current(self) -> CatalogSnapshot:
        """Return the current valid, non-archived published catalog snapshot."""
        sources = {}
        revisions = {}
        enabled = set()
        async with self._database.transaction() as store:
            rows = await store.catalog_definitions()
        for row, connector in rows:
            if row.archived:
                continue
            source = self._definition_source(row, connector.owner_id)
            if source is None:
                continue
            sources[row.connector_id] = source
            revisions[row.connector_id] = row.revision
            if connector.enabled:
                enabled.add(row.connector_id)
        return CatalogSnapshot(sources, revisions, frozenset(enabled))

    async def admin_catalog(self) -> tuple[CatalogConnectorDraft, ...]:
        """Return editable globally managed connector drafts."""
        async with self._database.transaction() as store:
            rows = await store.catalog_definitions(owner_id=None)
            return tuple(self._draft(row, conn) for row, conn in rows)

    async def private_catalog(self, user_id: UUID) -> tuple[CatalogConnectorDraft, ...]:
        """Return editable private connector drafts owned by a user."""
        async with self._database.transaction() as store:
            return tuple(
                self._draft(row, conn)
                for row, conn in await store.catalog_definitions(owner_id=user_id)
            )

    async def admin_user_connector(
        self, actor_id: UUID, connector_id: str
    ) -> CatalogConnectorDraft:
        """Return one user connector after confirming administrator access."""
        async with self._database.transaction() as store:
            await store.require_administrator(actor_id)
            result = await store.user_catalog_definition(connector_id)
            if result is None:
                raise CatalogNotFoundError("Connector not found.")
            return self._draft(*result)

    async def create_connector(  # noqa: PLR0913
        self,
        actor_id: UUID,
        profile_id: str | None = None,
        *,
        endpoint: str | None = None,
        authentication: WebAuthPolicy | None = None,
        credentials: CredentialInput | None = None,
        connector_id: str,
        namespace: str,
        label: str,
        description: str = "",
        icon: ConnectorIcon | None = None,
        tags: Sequence[str] = (),
        allowed_tools: Sequence[ToolSelector] = (),
        enabled: bool = False,
    ) -> CatalogConnectorDraft:
        """Create a disabled globally managed connector with validated credentials."""
        if enabled:
            raise CatalogValidationError("New connectors must start disabled.")
        endpoint = endpoint.strip() if endpoint is not None else None
        if authentication is not None and (profile_id is not None or not endpoint):
            raise CatalogAuthenticationError(
                "Enter an approved custom MCP endpoint for this authentication."
            )
        profile = self._find_profile(endpoint, profile_id) if authentication is None else None
        if authentication is not None and authentication.scope == "shared" and credentials is None:
            raise CatalogAuthenticationError("Add the shared MCP credentials before saving.")
        shared = _shared_payload(authentication, credentials) if credentials is not None else None
        fields: dict[str, object] = {
            "id": connector_id,
            "namespace": namespace,
            "label": label,
            "description": description,
            "icon": icon,
            "tags": tags,
            "allowed_tools": allowed_tools,
        }
        proposed = (
            self._custom_source(endpoint or "", fields, authentication)
            if profile is None
            else _define(profile, fields)
        )
        try:
            async with self._database.transaction() as store:
                await store.lock_administrator(actor_id)
                created = await store.insert_catalog_definition(
                    connector_id,
                    _definition_values(proposed, profile),
                    enabled=enabled,
                )
                if not created:
                    raise CatalogIdentifierConflictError("This connector ID is already reserved.")
                if shared is not None:
                    await store.save_catalog_credentials(connector_id, shared)
                await store.audit(actor_id, "admin.catalog.create", connector_id=connector_id)
                result = await store.lock_catalog_definition(connector_id, owner_id=None)
                assert result is not None  # noqa: S101 - inserted in the same transaction
                return self._draft(*result)
        except IntegrityError:
            raise CatalogIdentifierConflictError(
                "This connector ID or namespace is already reserved."
            ) from None

    async def create_private_connector(  # noqa: PLR0913
        self,
        user_id: UUID,
        *,
        endpoint: str,
        label: str,
        icon: ConnectorIcon | None = None,
        description: str = "",
        tags: Sequence[str] = DEFAULT_PRIVATE_TAGS,
        allowed_tools: Sequence[ToolSelector] = (),
        authentication: WebAuthPolicy | None = None,
    ) -> CatalogConnectorDraft:
        """Create an enabled private connector owned by one active user."""
        if authentication is not None and authentication.scope != "personal":
            raise CatalogAuthenticationError("A private MCP can only use personal credentials.")
        identifier = uuid4().hex
        connector_id = f"p-{identifier[:30]}"
        namespace_label = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        namespace = f"p-{namespace_label[:13].rstrip('-') or 'mcp'}-{identifier[16:]}"
        proposed = self._custom_source(
            endpoint.strip(),
            {
                "id": connector_id,
                "namespace": namespace,
                "label": label,
                "description": description,
                "icon": icon,
                "tags": tags,
                "allowed_tools": allowed_tools,
                "owner_id": user_id,
            },
            authentication,
        )
        try:
            async with self._database.transaction() as store:
                if not await store.lock_private_owner(user_id):
                    raise CatalogNotFoundError("Account not found.")
                created = await store.insert_catalog_definition(
                    connector_id, _definition_values(proposed, None), enabled=True, owner_id=user_id
                )
                if not created:
                    raise CatalogIdentifierConflictError("Private MCP ID already reserved.")
                await store.audit(user_id, "private.catalog.create", connector_id=connector_id)
                result = await store.lock_catalog_definition(connector_id, owner_id=user_id)
                assert result is not None  # noqa: S101 - inserted in the same transaction
                return self._draft(*result)
        except IntegrityError:
            raise CatalogIdentifierConflictError("Private MCP ID already reserved.") from None

    async def update_connector(  # noqa: PLR0913
        self,
        actor_id: UUID,
        connector_id: str,
        *,
        expected_revision: int,
        label: str,
        description: str,
        icon: ConnectorIcon | _IconUpdate | None = _IconUpdate.UNCHANGED,
        credentials: CredentialInput | None = None,
        tags: Sequence[str],
        allowed_tools: Sequence[ToolSelector],
        enabled: bool,
        connection: CatalogConnectionChange | None = None,
        new_connector_id: str | None = None,
        namespace: str | None = None,
        reset_access: bool = False,
    ) -> CatalogConnectorDraft:
        """Update a global connector with optimistic revision and reset checks."""
        try:
            async with self._database.transaction() as store:
                await store.lock_administrator(actor_id)
                result = await store.lock_catalog_definition(connector_id, owner_id=None)
                if result is None:
                    raise CatalogNotFoundError("Connector not found.")
                row, _ = result
                _assert_revision(row, expected_revision)
                changes: dict[str, object] = {
                    "id": connector_id if new_connector_id is None else new_connector_id,
                    "namespace": row.namespace if namespace is None else namespace,
                    "label": label,
                    "description": description,
                    "icon": row.icon if icon is _IconUpdate.UNCHANGED else icon,
                    "tags": tags,
                    "allowed_tools": allowed_tools,
                }
                updated = await self._update_definition(
                    store,
                    result,
                    changes,
                    connection=connection,
                    credentials=credentials,
                    reset_access=reset_access,
                    enabled=enabled,
                )
                await store.audit(
                    actor_id, "admin.catalog.update", connector_id=updated[0].connector_id
                )
                return self._draft(*updated)
        except IntegrityError:
            raise CatalogIdentifierConflictError(
                "This connector ID or namespace is already reserved."
            ) from None

    async def update_private_connector(  # noqa: PLR0913
        self,
        user_id: UUID,
        connector_id: str,
        *,
        expected_revision: int,
        label: str,
        description: str,
        icon: ConnectorIcon | _IconUpdate | None = _IconUpdate.UNCHANGED,
        tags: Sequence[str],
        allowed_tools: Sequence[ToolSelector],
        connection: CatalogConnectionChange | None = None,
        reset_access: bool = False,
        as_administrator: bool = False,
    ) -> CatalogConnectorDraft:
        """Update an owned private connector under a stable lock order."""
        async with self._database.transaction() as store:
            owner_id = user_id
            if as_administrator:
                await store.lock_administrator(user_id)
                connector = await store.get_connector(connector_id)
                if connector is None or connector.owner_id is None:
                    raise CatalogNotFoundError("Connector not found.")
                owner_id = connector.owner_id
            # Lock the owner before the connector because a connection reset can reinsert it.
            if not await store.lock_private_owner(owner_id, allow_suspended=as_administrator):
                raise CatalogNotFoundError("Account not found.")
            result = await store.lock_catalog_definition(connector_id, owner_id=owner_id)
            if result is None:
                raise CatalogNotFoundError("Connector not found.")
            row, _ = result
            _assert_revision(row, expected_revision)
            updated = await self._update_definition(
                store,
                result,
                {
                    "label": label,
                    "description": description,
                    "icon": row.icon if icon is _IconUpdate.UNCHANGED else icon,
                    "tags": tags,
                    "allowed_tools": allowed_tools,
                },
                connection=connection,
                reset_access=reset_access,
            )
            action = (
                "admin.private.catalog.update" if as_administrator else "private.catalog.update"
            )
            await store.audit(
                user_id,
                action,
                connector_id=connector_id,
                target_principal_id=owner_id if as_administrator else None,
            )
            return self._draft(*updated)

    def _propose_update(
        self,
        row: CatalogDefinition,
        owner_id: UUID | None,
        changes: dict[str, object],
        connection: CatalogConnectionChange | None,
    ) -> tuple[Upstream, Upstream | None]:
        """Build and validate a proposed source and deployment profile."""
        fields = _row_fields(row) | changes | {"owner_id": owner_id}
        if connection is None:
            source = self._definition_source(row, owner_id)
            if source is None:
                if owner_id is not None:
                    raise CatalogConflictError("The connector endpoint is no longer approved.")
                raise CatalogConflictError("The approved connection profile has changed.")
            return _define(source, fields), self._matching_profile(row)

        endpoint = connection.endpoint.strip()
        authentication = connection.authentication
        if owner_id is not None and (
            connection.use_deployment_profile
            or connection.profile_id is not None
            or (authentication is not None and authentication.scope != "personal")
        ):
            raise CatalogAuthenticationError("A private MCP can only use personal credentials.")
        if connection.use_deployment_profile:
            if authentication is not None:
                raise CatalogAuthenticationError(
                    "Use a custom MCP endpoint for this authentication."
                )
            profile = self._find_profile(endpoint, connection.profile_id)
            if profile is not None:
                return _define(profile, fields), profile
        elif connection.profile_id is not None:
            raise CatalogAuthenticationError(
                "A custom MCP endpoint cannot use a deployment profile."
            )
        return self._custom_source(endpoint, fields, authentication), None

    async def _update_definition(  # noqa: PLR0913
        self,
        store: Store,
        result: tuple[CatalogDefinition, Connector],
        changes: dict[str, object],
        *,
        connection: CatalogConnectionChange | None,
        credentials: CredentialInput | None = None,
        reset_access: bool,
        enabled: bool | None = None,
    ) -> tuple[CatalogDefinition, Connector]:
        """Apply metadata or identity changes and reset access when required."""
        row, connector = result
        proposed, profile = self._propose_update(row, connector.owner_id, changes, connection)
        profile_id = profile.id if profile is not None else ""
        needs_reset = (
            proposed.id != row.connector_id
            or profile_id != row.profile_id
            or _profile_identity(proposed) != row.profile_identity
            or _edited_managed_mtls(row, proposed)
        )
        if needs_reset and not reset_access:
            raise CatalogAccessResetRequired(
                "Confirm that this change clears credentials and connections."
            )
        if (
            needs_reset
            and proposed.web_auth is not None
            and proposed.web_auth.scope == "shared"
            and credentials is None
        ):
            raise CatalogAuthenticationError("Add new shared MCP credentials before saving.")
        shared = (
            _shared_payload(proposed.web_auth, credentials) if credentials is not None else None
        )
        if needs_reset:
            values = _definition_values(proposed, profile) | {"revision": row.revision + 1}
            owner_id = connector.owner_id
            replaced = await store.replace_catalog_definition(
                connector,
                proposed.id,
                values,
                enabled=connector.enabled if enabled is None else enabled,
            )
            if not replaced:
                raise CatalogIdentifierConflictError("This connector ID is already reserved.")
            replacement = await store.lock_catalog_definition(proposed.id, owner_id=owner_id)
            assert replacement is not None  # noqa: S101 - inserted in the same transaction
            result = replacement
        else:
            _revise_metadata(row, proposed)
            if enabled is not None:
                await store.upsert_connector(connector.id, enabled=enabled)
        if shared is not None:
            await store.save_catalog_credentials(proposed.id, shared)
        return result

    async def archive_connector(
        self, actor_id: UUID, connector_id: str, *, expected_revision: int
    ) -> None:
        """Archive and disable a global connector at an expected revision."""
        async with self._database.transaction() as store:
            await store.lock_administrator(actor_id)
            result = await store.lock_catalog_definition(connector_id, owner_id=None)
            if result is None:
                raise CatalogNotFoundError("Connector not found.")
            row, _ = result
            _assert_revision(row, expected_revision)
            row.archived = True
            row.revision += 1
            await store.upsert_connector(connector_id, enabled=False)
            await store.audit(actor_id, "admin.catalog.archive", connector_id=connector_id)

    async def delete_connector(
        self, actor_id: UUID, connector_id: str, *, expected_revision: int
    ) -> None:
        """Permanently delete a global connector at an expected revision."""
        async with self._database.transaction() as store:
            await store.lock_administrator(actor_id)
            result = await store.lock_catalog_definition(connector_id, owner_id=None)
            if result is None:
                raise CatalogNotFoundError("Connector not found.")
            row, _ = result
            _assert_revision(row, expected_revision, allow_archived=True)
            await store.delete_catalog_connector(connector_id)
            await store.audit(actor_id, "admin.catalog.delete", connector_id=connector_id)

    async def delete_private_connector(
        self, user_id: UUID, connector_id: str, *, expected_revision: int
    ) -> None:
        """Permanently delete a private connector owned by the active user."""
        async with self._database.transaction() as store:
            if not await store.lock_private_owner(user_id):
                raise CatalogNotFoundError("Account not found.")
            result = await store.lock_catalog_definition(connector_id, owner_id=user_id)
            if result is None:
                raise CatalogNotFoundError("Connector not found.")
            row, _ = result
            _assert_revision(row, expected_revision, allow_archived=True)
            await store.delete_catalog_connector(connector_id)
            await store.audit(user_id, "private.catalog.delete", connector_id=connector_id)
