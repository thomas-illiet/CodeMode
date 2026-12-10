"""Create the initial Code Mode Gateway schema.

Revision ID: 20261206_01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261206_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_identity_tables() -> None:
    """Create OIDC identities, service accounts, browser sessions, and MCP tokens."""
    op.create_table(
        "principals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("issuer", sa.String(512), nullable=False),
        sa.Column("subject", sa.String(256), nullable=False),
        sa.Column("account_type", sa.String(32), server_default=sa.text("'oidc'"), nullable=False),
        sa.Column("display_name", sa.String(256)),
        sa.Column("email", sa.String(320)),
        sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("suspended_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("issuer", "subject", name="uq_principals_identity"),
        sa.CheckConstraint(
            "(account_type = 'oidc' AND issuer <> 'urn:codemode:service-account') OR "
            "(account_type = 'service_account' AND "
            "issuer = 'urn:codemode:service-account' AND NOT is_admin AND email IS NULL AND "
            "subject ~ '^[a-z0-9][a-z0-9._-]{2,63}$')",
            name="ck_principals_account_type",
        ),
    )
    op.create_table(
        "service_account_credentials",
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("password_hash", sa.String(512), nullable=False),
        sa.Column(
            "password_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("length(password_hash) > 0", name="ck_service_account_password_hash"),
    )
    op.create_table(
        "trusted_identities",
        sa.Column("issuer", sa.String(512), primary_key=True),
        sa.Column("subject", sa.String(256), primary_key=True),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "browser_sessions",
        sa.Column("handle_digest", sa.LargeBinary(), primary_key=True),
        sa.Column("csrf_digest", sa.LargeBinary(), nullable=False),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("length(handle_digest) = 32", name="ck_sessions_handle_digest"),
        sa.CheckConstraint("length(csrf_digest) = 32", name="ck_sessions_csrf_digest"),
    )
    op.create_index("ix_browser_sessions_principal_id", "browser_sessions", ["principal_id"])
    op.create_index("ix_browser_sessions_expires_at", "browser_sessions", ["expires_at"])
    op.create_table(
        "mcp_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("scope", sa.String(64), server_default="codemode:tools", nullable=False),
        sa.Column("digest", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("length(digest) = 32", name="ck_mcp_tokens_digest"),
        sa.CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + INTERVAL '8760 hours'",
            name="ck_mcp_tokens_lifetime",
        ),
    )
    op.create_index("ix_mcp_tokens_principal_id", "mcp_tokens", ["principal_id"])


def _create_connector_tables() -> None:
    """Create connector definitions, credentials, and connection state."""
    op.create_table(
        "connectors",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", name="fk_connectors_owner_id", ondelete="CASCADE"),
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_connectors_owner_id", "connectors", ["owner_id"])
    op.create_table(
        "catalog_import_records", sa.Column("connector_id", sa.String(32), primary_key=True)
    )
    op.create_table(
        "catalog_definitions",
        sa.Column(
            "connector_id",
            sa.String(32),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("profile_id", sa.String(32), nullable=False),
        sa.Column("profile_identity", sa.String(64), nullable=False),
        sa.Column("custom_endpoint", sa.String(2048)),
        sa.Column("authentication", postgresql.JSONB(none_as_null=True)),
        sa.Column("namespace", sa.String(32), nullable=False, unique=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("icon", sa.String(16)),
        sa.Column("tags", postgresql.JSONB(), nullable=False),
        sa.Column("allowed_tools", postgresql.JSONB(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "(custom_endpoint IS NULL) = (profile_id <> '')",
            name="ck_catalog_definitions_endpoint_source",
        ),
        sa.CheckConstraint(
            "authentication IS NULL OR "
            "(custom_endpoint IS NOT NULL AND jsonb_typeof(authentication) = 'object')",
            name="ck_catalog_definitions_authentication_source",
        ),
    )
    op.create_table(
        "catalog_secrets",
        sa.Column(
            "connector_id",
            sa.String(32),
            sa.ForeignKey("catalog_definitions.connector_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=False),
    )
    op.create_table(
        "oauth_attempts",
        sa.Column("state_digest", sa.LargeBinary(), primary_key=True),
        sa.Column("binding_digest", sa.LargeBinary(), nullable=False),
        sa.Column("purpose", sa.String(64), nullable=False),
        sa.Column("verifier_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("verifier_key_id", sa.String(64), nullable=False),
        sa.Column("nonce_digest", sa.LargeBinary()),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id", ondelete="CASCADE")),
        sa.Column(
            "connector_id", sa.String(32), sa.ForeignKey("connectors.id", ondelete="CASCADE")
        ),
        sa.Column("redirect_uri", sa.String(2048)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(state_digest) = 32", name="ck_oauth_state_digest"),
        sa.CheckConstraint("length(binding_digest) = 32", name="ck_oauth_binding_digest"),
    )
    op.create_index("ix_oauth_attempts_expires_at", "oauth_attempts", ["expires_at"])
    op.create_index("ix_oauth_attempts_connector_id", "oauth_attempts", ["connector_id"])
    op.create_table(
        "connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "connector_id",
            sa.String(32),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "principal_id", "connector_id", name="uq_connections_principal_connector"
        ),
        sa.CheckConstraint("method IN ('personal', 'shared')", name="ck_connections_method"),
        sa.CheckConstraint("revision >= 1", name="ck_connections_revision"),
    )
    op.create_index("ix_connections_connector_id", "connections", ["connector_id"])
    op.create_table(
        "connection_secrets",
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("connections.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=False),
    )


def _create_observability_tables() -> None:
    """Create the audit log and initialize daily usage aggregation."""
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("principal_id", sa.Uuid(), sa.ForeignKey("principals.id", ondelete="SET NULL")),
        sa.Column(
            "target_principal_id", sa.Uuid(), sa.ForeignKey("principals.id", ondelete="SET NULL")
        ),
        sa.Column("connector_id", sa.String(32)),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])
    op.create_table(
        "daily_usage",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("principals.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("admissions", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("closed_admissions", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("successes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("errors", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("timeouts", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("cancellations", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("duration_sum_ms", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("duration_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.CheckConstraint(
            "admissions >= 0 AND closed_admissions >= 0 AND successes >= 0 AND errors >= 0 "
            "AND timeouts >= 0 AND cancellations >= 0 AND duration_sum_ms >= 0 "
            "AND duration_count >= 0",
            name="ck_daily_usage_nonnegative",
        ),
    )
    op.create_index("ix_daily_usage_principal_day", "daily_usage", ["principal_id", "day"])
    op.create_table(
        "usage_ingestion",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("generation", sa.Uuid()),
        sa.Column("last_id", sa.String(41), server_default="0-0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="ck_usage_ingestion_singleton"),
    )
    op.execute("INSERT INTO usage_ingestion (id) VALUES (1)")


def _grant_runtime_access() -> None:
    """Grant each runtime role the minimum privileges it needs on the new schema."""
    op.execute(
        """
        DO $grants$
        BEGIN
            IF (SELECT count(*) FROM pg_roles
                WHERE rolname IN ('codemode_portal', 'codemode_mcp', 'codemode_worker')) <> 3 THEN
                RAISE EXCEPTION 'Provision all Code Mode runtime roles before migrating';
            END IF;
        END;
        $grants$
        """,
    )
    op.execute("GRANT USAGE ON SCHEMA public TO codemode_portal, codemode_mcp, codemode_worker")
    op.execute("GRANT SELECT ON alembic_version TO codemode_portal, codemode_mcp, codemode_worker")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON principals, trusted_identities, browser_sessions, "
        "oauth_attempts, connections, connection_secrets, service_account_credentials "
        "TO codemode_portal"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON mcp_tokens TO codemode_portal")
    op.execute("GRANT SELECT, INSERT, DELETE ON connectors TO codemode_portal")
    op.execute("GRANT UPDATE (enabled, updated_at) ON connectors TO codemode_portal")
    op.execute(
        "GRANT SELECT, INSERT ON audit_events, catalog_import_records, catalog_definitions, "
        "catalog_secrets TO codemode_portal"
    )
    op.execute(
        "GRANT UPDATE (label, description, tags, allowed_tools, revision, archived, "
        "icon, namespace) ON catalog_definitions TO codemode_portal"
    )
    op.execute("GRANT UPDATE (ciphertext, key_id) ON catalog_secrets TO codemode_portal")
    op.execute("GRANT SELECT ON daily_usage, usage_ingestion TO codemode_portal")
    op.execute(
        "GRANT SELECT ON principals, trusted_identities, mcp_tokens, connectors, connections, "
        "connection_secrets, catalog_definitions, catalog_secrets TO codemode_mcp"
    )
    op.execute("GRANT INSERT ON audit_events TO codemode_mcp")
    op.execute("GRANT SELECT (id) ON principals TO codemode_worker")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON daily_usage TO codemode_worker")
    op.execute("GRANT SELECT, UPDATE ON usage_ingestion TO codemode_worker")


def upgrade() -> None:
    """Create all application tables and grant runtime access on a fresh database."""
    _create_identity_tables()
    _create_connector_tables()
    _create_observability_tables()
    _grant_runtime_access()


def downgrade() -> None:
    """Remove the application schema and its runtime privileges."""
    op.execute(
        "REVOKE SELECT ON alembic_version FROM codemode_portal, codemode_mcp, codemode_worker"
    )
    op.execute("REVOKE USAGE ON SCHEMA public FROM codemode_portal, codemode_mcp, codemode_worker")
    op.drop_table("usage_ingestion")
    op.drop_table("daily_usage")
    op.drop_table("audit_events")
    op.drop_table("connection_secrets")
    op.drop_table("connections")
    op.drop_table("oauth_attempts")
    op.drop_table("catalog_secrets")
    op.drop_table("catalog_definitions")
    op.drop_table("catalog_import_records")
    op.drop_table("connectors")
    op.drop_table("mcp_tokens")
    op.drop_table("browser_sessions")
    op.drop_table("trusted_identities")
    op.drop_table("service_account_credentials")
    op.drop_table("principals")
