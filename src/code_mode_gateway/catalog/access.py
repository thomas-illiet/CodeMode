"""Define identities and protocols used at catalog authorization boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from uuid import UUID

    from code_mode_gateway.catalog.config import Upstream
    from code_mode_gateway.upstreams.managed_auth import PreparedCredentials
    from code_mode_gateway.upstreams.personal import ConnectorCredential


@dataclass(frozen=True)
class BearerPrincipal:
    """Identify a user authenticated by a locally issued bearer token."""

    user_id: UUID
    token_id: UUID


@dataclass(frozen=True)
class TrustedPrincipal:
    """Identify a user asserted by a mutually trusted transport source."""

    user_id: UUID
    source: str
    subject: str


type RequestPrincipal = BearerPrincipal | TrustedPrincipal
type ConnectorRevision = tuple[int, datetime, UUID | None]
type ToolKey = tuple[str, str]


class RequestAuthority(Protocol):
    """Resolve and revalidate the identity attached to an MCP request."""

    def principal(self) -> RequestPrincipal | None:
        """Return the principal attached to the current request, if any."""
        ...

    async def is_current(self, principal: RequestPrincipal) -> bool:
        """Return whether the supplied principal remains authorized."""
        ...


class PersonalConnectors(Protocol):
    """Provide user-scoped connector state to the runtime catalog."""

    async def available(self, user_id: UUID) -> dict[str, ConnectorRevision]:
        """Return every visible active connector and its authorization revision."""
        ...

    async def credential(self, user_id: UUID, upstream_id: str, /) -> ConnectorCredential:
        """Return current credentials for one user-scoped upstream."""
        ...

    async def prepare_managed(
        self, source: Upstream, material: dict[str, str] | None = None, /
    ) -> PreparedCredentials:
        """Prepare managed authentication material for an upstream call."""
        ...

    async def is_current(
        self, user_id: UUID, upstream_id: str, credential: ConnectorCredential, /
    ) -> bool:
        """Return whether observed connector credentials remain current."""
        ...
