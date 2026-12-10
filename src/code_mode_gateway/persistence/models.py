"""Database records for identities, personal MCP access, and connections."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MCP_TOOL_SCOPE = "codemode:tools"
OIDC_ACCOUNT_TYPE = "oidc"
SERVICE_ACCOUNT_TYPE = "service_account"
SERVICE_ACCOUNT_ISSUER = "urn:codemode:service-account"
type AccountType = Literal["oidc", "service_account"]


class Base(DeclarativeBase):
    """Provide the declarative base for all gateway database records."""


class Principal(Base):
    """Persist an OIDC user or non-administrative service account."""

    __tablename__ = "principals"
    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_principals_identity"),
        CheckConstraint(
            "(account_type = 'oidc' AND issuer <> 'urn:codemode:service-account') OR "
            "(account_type = 'service_account' AND "
            "issuer = 'urn:codemode:service-account' AND NOT is_admin AND email IS NULL AND "
            "subject ~ '^[a-z0-9][a-z0-9._-]{2,63}$')",
            name="ck_principals_account_type",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(256))
    account_type: Mapped[AccountType] = mapped_column(String(32), server_default=text("'oidc'"))
    display_name: Mapped[str | None] = mapped_column(String(256))
    email: Mapped[str | None] = mapped_column(String(320))
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ServiceAccountCredential(Base):
    """Persist a service account password hash and rotation timestamp."""

    __tablename__ = "service_account_credentials"
    __table_args__ = (
        CheckConstraint("length(password_hash) > 0", name="ck_service_account_password_hash"),
    )

    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), primary_key=True
    )
    password_hash: Mapped[str] = mapped_column(String(512))
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DailyUsage(Base):
    """Persist daily usage counters for one principal."""

    __tablename__ = "daily_usage"
    __table_args__ = (
        Index("ix_daily_usage_principal_day", "principal_id", "day"),
        CheckConstraint(
            "admissions >= 0 AND closed_admissions >= 0 AND successes >= 0 AND errors >= 0 "
            "AND timeouts >= 0 AND cancellations >= 0 AND duration_sum_ms >= 0 "
            "AND duration_count >= 0",
            name="ck_daily_usage_nonnegative",
        ),
    )

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), primary_key=True
    )
    admissions: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    closed_admissions: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    successes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    errors: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    timeouts: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    cancellations: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    duration_sum_ms: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    duration_count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class UsageIngestion(Base):
    """Persist the singleton Redis usage-stream ingestion checkpoint."""

    __tablename__ = "usage_ingestion"
    __table_args__ = (CheckConstraint("id = 1", name="ck_usage_ingestion_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    generation: Mapped[UUID | None] = mapped_column(Uuid)
    last_id: Mapped[str] = mapped_column(String(41), server_default=text("'0-0'"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrustedIdentity(Base):
    """Map a trusted upstream identity to an OIDC portal principal."""

    __tablename__ = "trusted_identities"

    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(256), primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrowserSession(Base):
    """Persist a hashed browser session and its CSRF binding."""

    __tablename__ = "browser_sessions"
    __table_args__ = (
        CheckConstraint("length(handle_digest) = 32", name="ck_sessions_handle_digest"),
        CheckConstraint("length(csrf_digest) = 32", name="ck_sessions_csrf_digest"),
        Index("ix_browser_sessions_principal_id", "principal_id"),
        Index("ix_browser_sessions_expires_at", "expires_at"),
    )

    handle_digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    csrf_digest: Mapped[bytes] = mapped_column(LargeBinary)
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthRecord(Base):
    """Persist a one-time encrypted OAuth attempt until consumption."""

    __tablename__ = "oauth_attempts"
    __table_args__ = (
        CheckConstraint("length(state_digest) = 32", name="ck_oauth_state_digest"),
        CheckConstraint("length(binding_digest) = 32", name="ck_oauth_binding_digest"),
        Index("ix_oauth_attempts_expires_at", "expires_at"),
        Index("ix_oauth_attempts_connector_id", "connector_id"),
    )

    state_digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    binding_digest: Mapped[bytes] = mapped_column(LargeBinary)
    purpose: Mapped[str] = mapped_column(String(64))
    verifier_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    verifier_key_id: Mapped[str] = mapped_column(String(64))
    nonce_digest: Mapped[bytes | None] = mapped_column(LargeBinary)
    principal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE")
    )
    connector_id: Mapped[str | None] = mapped_column(
        ForeignKey("connectors.id", ondelete="CASCADE")
    )
    redirect_uri: Mapped[str | None] = mapped_column(String(2048))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class McpToken(Base):
    """Persist MCP bearer-token metadata and its cryptographic digest."""

    __tablename__ = "mcp_tokens"
    __table_args__ = (
        CheckConstraint("length(digest) = 32", name="ck_mcp_tokens_digest"),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + INTERVAL '8760 hours'",
            name="ck_mcp_tokens_lifetime",
        ),
        Index("ix_mcp_tokens_principal_id", "principal_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(100))
    scope: Mapped[str] = mapped_column(String(64), server_default=MCP_TOOL_SCOPE)
    digest: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Connector(Base):
    """Persist global or private connector ownership and enabled state."""

    __tablename__ = "connectors"
    __table_args__ = (Index("ix_connectors_owner_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("principals.id", name="fk_connectors_owner_id", ondelete="CASCADE")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CatalogImportRecord(Base):
    """Reserve every published connector ID, including IDs removed from the catalogue."""

    __tablename__ = "catalog_import_records"

    connector_id: Mapped[str] = mapped_column(String(32), primary_key=True)


class CatalogDefinition(Base):
    """Persist the editable definition and revision of a connector."""

    __tablename__ = "catalog_definitions"
    __table_args__ = (
        CheckConstraint(
            "(custom_endpoint IS NULL) = (profile_id <> '')",
            name="ck_catalog_definitions_endpoint_source",
        ),
        CheckConstraint(
            "authentication IS NULL OR "
            "(custom_endpoint IS NOT NULL AND jsonb_typeof(authentication) = 'object')",
            name="ck_catalog_definitions_authentication_source",
        ),
    )

    connector_id: Mapped[str] = mapped_column(
        ForeignKey("connectors.id", ondelete="CASCADE"), primary_key=True
    )
    profile_id: Mapped[str] = mapped_column(String(32))
    profile_identity: Mapped[str] = mapped_column(String(64))
    custom_endpoint: Mapped[str | None] = mapped_column(String(2048))
    authentication: Mapped[dict[str, str | None] | None] = mapped_column(JSONB(none_as_null=True))
    namespace: Mapped[str] = mapped_column(String(32), unique=True)
    label: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500))
    icon: Mapped[str | None] = mapped_column(String(16))
    tags: Mapped[list[str]] = mapped_column(JSONB)
    allowed_tools: Mapped[list[dict[str, str | list[str]]]] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    archived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class CatalogSecret(Base):
    """Persist encrypted shared credentials for a catalog connector."""

    __tablename__ = "catalog_secrets"

    connector_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_definitions.connector_id", ondelete="CASCADE"), primary_key=True
    )
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_id: Mapped[str] = mapped_column(String(64))


class Connection(Base):
    """Persist one principal's effective connection to a connector."""

    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("principal_id", "connector_id", name="uq_connections_principal_connector"),
        CheckConstraint("revision >= 1", name="ck_connections_revision"),
        CheckConstraint("method IN ('personal', 'shared')", name="ck_connections_method"),
        Index("ix_connections_connector_id", "connector_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id", ondelete="CASCADE"))
    connector_id: Mapped[str] = mapped_column(ForeignKey("connectors.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(32))
    revision: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConnectionSecret(Base):
    """Persist encrypted personal credentials for a connection."""

    __tablename__ = "connection_secrets"

    connection_id: Mapped[UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"),
        primary_key=True,
    )
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_id: Mapped[str] = mapped_column(String(64))


class AuditEvent(Base):
    """Persist a bounded symbolic administrative audit event."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_created_at", "created_at"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    principal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="SET NULL")
    )
    target_principal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="SET NULL"),
    )
    connector_id: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
