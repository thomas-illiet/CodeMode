"""Issue, list, revoke, and verify hashed MCP bearer tokens."""

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from code_mode_gateway.persistence.base import StoreBase
from code_mode_gateway.persistence.models import MCP_TOOL_SCOPE, McpToken, Principal

_FORMAT = re.compile(r"cmg_([0-9a-f]{32})\.([A-Za-z0-9_-]{43})\Z")
_MAX_LABEL_LENGTH = 100
MAX_MCP_TOKEN_LIFETIME = timedelta(days=365)


@dataclass(frozen=True)
class VerifiedToken:
    """Contain the trusted identity and scope resolved from a bearer token."""

    id: UUID
    principal_id: UUID
    expires_at: datetime
    scope: str

    @property
    def token_id(self) -> UUID:
        """Return the stable token identifier used by authorization callers."""
        return self.id


class McpTokenStore(StoreBase):
    """Persist and validate MCP bearer tokens without storing plaintext."""

    async def issue_mcp_token(
        self,
        principal_id: UUID,
        label: str,
        expires_at: datetime,
    ) -> tuple[McpToken, str]:
        """Issue a bounded-lifetime token for an active principal."""
        now = datetime.now(UTC)
        if expires_at.utcoffset() is None or not now < expires_at <= now + MAX_MCP_TOKEN_LIFETIME:
            raise ValueError("MCP token expiry must be within 365 days.")
        if not label.strip() or len(label) > _MAX_LABEL_LENGTH:
            raise ValueError("A label of 1 to 100 characters is required.")
        owner = await self.session.scalar(
            select(Principal)
            .where(Principal.id == principal_id, Principal.suspended_at.is_(None))
            .with_for_update(),
        )
        if owner is None:
            raise ValueError("MCP tokens require an active principal.")
        token_id = uuid4()
        value = f"cmg_{token_id.hex}.{secrets.token_urlsafe(32)}"
        row = McpToken(
            id=token_id,
            principal_id=principal_id,
            label=label.strip(),
            scope=MCP_TOOL_SCOPE,
            digest=sha256(value.encode()).digest(),
            created_at=now,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row, value

    async def list_mcp_tokens(self, principal_id: UUID) -> list[McpToken]:
        """List token metadata for a principal in reverse creation order."""
        return list(
            await self.session.scalars(
                select(McpToken)
                .where(McpToken.principal_id == principal_id)
                .order_by(McpToken.created_at.desc()),
            ),
        )

    async def revoke_mcp_token(self, principal_id: UUID, token_id: UUID) -> bool:
        """Revoke an active token owned by a principal."""
        return (
            await self.session.scalar(
                update(McpToken)
                .where(
                    McpToken.id == token_id,
                    McpToken.principal_id == principal_id,
                    McpToken.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
                .returning(McpToken.id),
            )
            is not None
        )

    async def verify_mcp_token(self, bearer: str) -> VerifiedToken | None:
        """Verify a bearer value and resolve its active principal and scope."""
        matched = _FORMAT.fullmatch(bearer)
        if matched is None:
            return None
        token_id = UUID(hex=matched[1])
        token = await self.session.scalar(
            select(McpToken)
            .join(Principal)
            .where(
                McpToken.id == token_id,
                McpToken.revoked_at.is_(None),
                McpToken.expires_at > func.now(),
                Principal.suspended_at.is_(None),
            ),
        )
        if token is None or not secrets.compare_digest(
            token.digest, sha256(bearer.encode()).digest()
        ):
            return None
        return VerifiedToken(token.id, token.principal_id, token.expires_at, token.scope)

    async def verify_mcp_token_id(self, principal_id: UUID, token_id: UUID) -> bool:
        """Return whether a token ID remains valid for an active principal."""
        token = await self.session.scalar(
            select(McpToken.id)
            .join(Principal)
            .where(
                McpToken.id == token_id,
                McpToken.principal_id == principal_id,
                McpToken.scope == MCP_TOOL_SCOPE,
                McpToken.revoked_at.is_(None),
                McpToken.expires_at > func.now(),
                Principal.suspended_at.is_(None),
            ),
        )
        return token is not None
