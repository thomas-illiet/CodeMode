"""Persist portal principals, sessions, identities, and account policy."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from code_mode_gateway.persistence.base import StoreBase
from code_mode_gateway.persistence.connections import (
    PERSONAL_CONNECTION_METHOD,
    SHARED_CONNECTION_METHOD,
)
from code_mode_gateway.persistence.crypto import SecretUnavailableError, oauth_binding
from code_mode_gateway.persistence.models import (
    OIDC_ACCOUNT_TYPE,
    SERVICE_ACCOUNT_ISSUER,
    SERVICE_ACCOUNT_TYPE,
    BrowserSession,
    Connection,
    ConnectionSecret,
    McpToken,
    OAuthRecord,
    Principal,
    ServiceAccountCredential,
    TrustedIdentity,
)

ACCOUNT_ADMIN_LOCK = 2026120507
type PortalRole = Literal["user", "admin"]


class AccountNotFoundError(ValueError):
    """The selected portal account does not exist."""


class AccountForbiddenError(ValueError):
    """An active portal administrator is required."""


class AccountConflictError(ValueError):
    """An account change would leave administration unavailable."""


@dataclass(frozen=True)
class ConnectorAccount:
    """Describe one account's effective state for a connector."""

    principal_id: UUID
    display_name: str
    account_type: Literal["oidc", "service_account"]
    login: str | None
    configured: bool
    enabled: bool
    status: str


@dataclass(frozen=True)
class OAuthAttempt:
    """Contain a consumed OAuth attempt and its decrypted verifier."""

    purpose: str
    expires_at: datetime
    verifier: str = field(repr=False)
    nonce_digest: bytes | None = None
    principal_id: UUID | None = None
    connector_id: str | None = None
    redirect_uri: str | None = None


class AccountStore(StoreBase):
    """Manage portal accounts, administrators, sessions, and OAuth state."""

    async def upsert_principal(
        self,
        issuer: str,
        subject: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
    ) -> Principal:
        """Create or refresh an OIDC principal from verified identity claims."""
        if issuer == SERVICE_ACCOUNT_ISSUER:
            raise ValueError("The service-account issuer is reserved.")
        stmt = insert(Principal).values(
            id=uuid4(),
            issuer=issuer,
            subject=subject,
            account_type=OIDC_ACCOUNT_TYPE,
            display_name=display_name,
            email=email,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[Principal.issuer, Principal.subject],
            set_={"display_name": display_name, "email": email},
        ).returning(Principal)
        return (
            await self.session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one()

    async def get_principal(self, principal_id: UUID) -> Principal | None:
        """Return a principal by identifier."""
        return await self.session.get(Principal, principal_id)

    async def find_principal(self, issuer: str, subject: str) -> Principal | None:
        """Find an OIDC principal by its issuer and subject."""
        return await self.session.scalar(
            select(Principal).where(
                Principal.issuer == issuer,
                Principal.subject == subject,
                Principal.account_type == OIDC_ACCOUNT_TYPE,
            ),
        )

    async def list_principals(self) -> list[Principal]:
        """List OIDC principals in creation order."""
        return list(
            await self.session.scalars(
                select(Principal)
                .where(Principal.account_type == OIDC_ACCOUNT_TYPE)
                .order_by(Principal.created_at)
            )
        )

    async def _principals_page(
        self,
        query: str,
        page: int,
        page_size: int,
        *,
        account_type: Literal["oidc", "service_account"] | None,
    ) -> tuple[list[Principal], int, int]:
        """Return a bounded page of principals for an optional account type."""
        statement = select(Principal)
        if account_type is not None:
            statement = statement.where(Principal.account_type == account_type)
        if query:
            statement = statement.where(
                or_(
                    Principal.display_name.icontains(query, autoescape=True),
                    Principal.email.icontains(query, autoescape=True),
                    Principal.subject.icontains(query, autoescape=True),
                )
            )
        total = (
            await self.session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        )
        current = min(page, max(1, (total + page_size - 1) // page_size))
        rows = await self.session.scalars(
            statement.order_by(Principal.created_at, Principal.id)
            .offset((current - 1) * page_size)
            .limit(page_size)
        )
        return list(rows), total, current

    async def list_principals_page(
        self, query: str, page: int, page_size: int
    ) -> tuple[list[Principal], int, int]:
        """Return a filtered page containing only OIDC principals."""
        return await self._principals_page(query, page, page_size, account_type=OIDC_ACCOUNT_TYPE)

    async def _service_account_record(
        self, principal_id: UUID, *, for_update: bool = False
    ) -> tuple[Principal, ServiceAccountCredential] | None:
        """Return a service-account principal and credential, optionally locked."""
        statement = (
            select(Principal, ServiceAccountCredential)
            .join(
                ServiceAccountCredential,
                ServiceAccountCredential.principal_id == Principal.id,
            )
            .where(
                Principal.id == principal_id,
                Principal.account_type == SERVICE_ACCOUNT_TYPE,
                Principal.issuer == SERVICE_ACCOUNT_ISSUER,
            )
        )
        if for_update:
            statement = statement.with_for_update()
        row = (await self.session.execute(statement)).one_or_none()
        return None if row is None else (row[0], row[1])

    async def list_service_accounts_page(
        self, query: str, page: int, page_size: int
    ) -> tuple[list[tuple[Principal, datetime]], int, int]:
        """Return a filtered page of service accounts and password dates."""
        statement = (
            select(Principal, ServiceAccountCredential.password_changed_at)
            .join(
                ServiceAccountCredential,
                ServiceAccountCredential.principal_id == Principal.id,
            )
            .where(
                Principal.account_type == SERVICE_ACCOUNT_TYPE,
                Principal.issuer == SERVICE_ACCOUNT_ISSUER,
            )
        )
        if query:
            statement = statement.where(
                or_(
                    Principal.display_name.icontains(query, autoescape=True),
                    Principal.subject.icontains(query, autoescape=True),
                )
            )
        total = (
            await self.session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        )
        current = min(page, max(1, (total + page_size - 1) // page_size))
        rows = await self.session.execute(
            statement.order_by(Principal.created_at, Principal.id)
            .offset((current - 1) * page_size)
            .limit(page_size)
        )
        return [(row[0], row[1]) for row in rows], total, current

    async def get_service_account(self, principal_id: UUID) -> tuple[Principal, datetime] | None:
        """Return one service account with its password-change timestamp."""
        row = await self._service_account_record(principal_id)
        return None if row is None else (row[0], row[1].password_changed_at)

    async def create_service_account(
        self,
        actor_id: UUID,
        login: str,
        display_name: str,
        password_hash: str,
    ) -> tuple[Principal, datetime]:
        """Create a non-administrative service account under administrator lock."""
        await self.lock_administrator(actor_id)
        statement = (
            insert(Principal)
            .values(
                id=uuid4(),
                issuer=SERVICE_ACCOUNT_ISSUER,
                subject=login,
                account_type=SERVICE_ACCOUNT_TYPE,
                display_name=display_name,
                email=None,
                is_admin=False,
            )
            .on_conflict_do_nothing(index_elements=[Principal.issuer, Principal.subject])
            .returning(Principal)
        )
        principal = (await self.session.execute(statement)).scalar_one_or_none()
        if principal is None:
            raise AccountConflictError("A service account already uses this login.")
        credential = ServiceAccountCredential(
            principal_id=principal.id,
            password_hash=password_hash,
        )
        self.session.add(credential)
        await self.session.flush()
        return principal, credential.password_changed_at

    async def update_service_account(
        self,
        actor_id: UUID,
        principal_id: UUID,
        display_name: str,
    ) -> tuple[Principal, datetime]:
        """Update a service account's display name under administrator lock."""
        await self.lock_administrator(actor_id)
        row = await self._service_account_record(principal_id, for_update=True)
        if row is None:
            raise AccountNotFoundError("Service account not found.")
        principal, credential = row
        principal.display_name = display_name
        await self.session.flush()
        return principal, credential.password_changed_at

    async def rotate_service_account_password(
        self,
        actor_id: UUID,
        principal_id: UUID,
        password_hash: str,
    ) -> tuple[Principal, datetime]:
        """Replace a service account password hash and rotation timestamp."""
        await self.lock_administrator(actor_id)
        row = await self._service_account_record(principal_id, for_update=True)
        if row is None:
            raise AccountNotFoundError("Service account not found.")
        principal, credential = row
        credential.password_hash = password_hash
        credential.password_changed_at = datetime.now(UTC)
        await self.session.flush()
        return principal, credential.password_changed_at

    async def _apply_principal_suspension(self, principal_id: UUID, *, suspended: bool) -> bool:
        """Set suspension state and revoke active access when suspending."""
        result = await self.session.scalar(
            update(Principal)
            .where(Principal.id == principal_id)
            .values(suspended_at=func.now() if suspended else None)
            .returning(Principal.id)
        )
        if result is None:
            return False
        if suspended:
            await self.session.execute(
                delete(BrowserSession).where(BrowserSession.principal_id == principal_id)
            )
            await self.session.execute(
                update(McpToken)
                .where(McpToken.principal_id == principal_id, McpToken.revoked_at.is_(None))
                .values(revoked_at=func.now())
            )
        return True

    async def set_service_account_suspended(
        self,
        actor_id: UUID,
        principal_id: UUID,
        suspended: bool,  # noqa: FBT001
    ) -> None:
        """Suspend or reactivate a service account as an administrator."""
        await self.lock_administrator(actor_id)
        row = await self._service_account_record(principal_id, for_update=True)
        if row is None:
            raise AccountNotFoundError("Service account not found.")
        await self._apply_principal_suspension(principal_id, suspended=suspended)

    async def delete_service_account(self, actor_id: UUID, principal_id: UUID) -> None:
        """Delete a service account under administrator lock."""
        await self.lock_administrator(actor_id)
        row = await self._service_account_record(principal_id, for_update=True)
        if row is None:
            raise AccountNotFoundError("Service account not found.")
        await self.session.execute(delete(Principal).where(Principal.id == principal_id))

    async def service_account_login(self, login: str) -> tuple[UUID, str] | None:
        """Resolve a service-account login to its identifier and password hash."""
        row = (
            await self.session.execute(
                select(Principal.id, ServiceAccountCredential.password_hash)
                .join(
                    ServiceAccountCredential,
                    ServiceAccountCredential.principal_id == Principal.id,
                )
                .where(
                    Principal.account_type == SERVICE_ACCOUNT_TYPE,
                    Principal.issuer == SERVICE_ACCOUNT_ISSUER,
                    Principal.subject == login,
                )
            )
        ).one_or_none()
        return None if row is None else (row[0], row[1])

    async def lock_service_account_login(
        self,
        principal_id: UUID,
        expected_password_hash: str,
        replacement_password_hash: str | None = None,
    ) -> bool:
        """Lock a valid active login and optionally upgrade its password hash."""
        row = (
            await self.session.execute(
                select(Principal.id, ServiceAccountCredential)
                .join(
                    ServiceAccountCredential,
                    ServiceAccountCredential.principal_id == Principal.id,
                )
                .where(
                    Principal.id == principal_id,
                    Principal.account_type == SERVICE_ACCOUNT_TYPE,
                    Principal.issuer == SERVICE_ACCOUNT_ISSUER,
                    Principal.suspended_at.is_(None),
                    ServiceAccountCredential.password_hash == expected_password_hash,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return False
        if replacement_password_hash is not None:
            row[1].password_hash = replacement_password_hash
            await self.session.flush()
        return True

    async def _lock_administrators(self) -> None:
        """Serialize changes that can affect administrator availability."""
        await self.session.execute(select(func.pg_advisory_xact_lock(ACCOUNT_ADMIN_LOCK)))

    async def lock_administrator(self, principal_id: UUID) -> None:
        """Acquire the administrator lock and require an eligible actor."""
        await self._lock_administrators()
        await self.require_administrator(principal_id)

    async def require_administrator(self, principal_id: UUID) -> None:
        """Require an active OIDC principal with administrator privileges."""
        principal = await self.session.get(Principal, principal_id, populate_existing=True)
        if (
            principal is None
            or principal.account_type != OIDC_ACCOUNT_TYPE
            or principal.suspended_at is not None
            or not principal.is_admin
        ):
            raise AccountForbiddenError("This action requires an active administrator.")

    async def _active_administrators(self) -> int:
        """Count active OIDC administrators in the current transaction."""
        return (
            await self.session.scalar(
                select(func.count(Principal.id)).where(
                    Principal.account_type == OIDC_ACCOUNT_TYPE,
                    Principal.is_admin.is_(True),
                    Principal.suspended_at.is_(None),
                )
            )
            or 0
        )

    async def _protect_last_administrator(self, principal: Principal) -> None:
        """Reject a change that would remove the final active administrator."""
        if (
            principal.is_admin
            and principal.suspended_at is None
            and await self._active_administrators() <= 1
        ):
            raise AccountConflictError("At least one active administrator is required.")

    async def change_principal_role(
        self, actor_id: UUID, principal_id: UUID, role: PortalRole
    ) -> bool:
        """Promote or demote an OIDC principal while preserving administration."""
        await self.lock_administrator(actor_id)
        target = await self.session.get(Principal, principal_id, populate_existing=True)
        if target is None or target.account_type != OIDC_ACCOUNT_TYPE:
            raise AccountNotFoundError("Account not found.")
        is_admin = role == "admin"
        if target.is_admin == is_admin:
            return False
        if not is_admin:
            if actor_id == principal_id:
                raise AccountConflictError("You cannot change your own administrator role.")
            await self._protect_last_administrator(target)
        target.is_admin = is_admin
        await self.session.flush()
        return True

    async def delete_principal(self, actor_id: UUID, principal_id: UUID) -> None:
        """Delete an OIDC principal while protecting the acting and last admins."""
        await self.lock_administrator(actor_id)
        if actor_id == principal_id:
            raise AccountConflictError("You cannot delete your own account.")
        target = await self.session.get(Principal, principal_id, populate_existing=True)
        if target is None or target.account_type != OIDC_ACCOUNT_TYPE:
            raise AccountNotFoundError("Account not found.")
        await self._protect_last_administrator(target)
        await self.session.execute(delete(Principal).where(Principal.id == principal_id))

    async def bootstrap_admin(self, issuer: str, subject: str) -> tuple[Principal, bool]:
        """Promote the first active OIDC principal to administrator exactly once."""
        await self._lock_administrators()
        principal = await self.find_principal(issuer, subject)
        if principal is None or principal.suspended_at is not None:
            raise AccountNotFoundError("The active OIDC account must sign in before bootstrap.")
        if principal.is_admin:
            return principal, False
        if await self._active_administrators():
            raise AccountConflictError("An active administrator is already configured.")
        principal.is_admin = True
        await self.session.flush()
        return principal, True

    async def connector_accounts_page(  # noqa: PLR0913 - explicit connector policy and pagination
        self,
        connector_id: str,
        query: str,
        page: int,
        page_size: int,
        *,
        personal: bool,
        globally_enabled: bool,
    ) -> tuple[list[ConnectorAccount], int, int]:
        """Return paginated accounts with effective state for one connector."""
        principals, total, current = await self._principals_page(
            query, page, page_size, account_type=None
        )
        connections = {}
        if principals:
            rows = await self.session.execute(
                select(Connection, ConnectionSecret.connection_id)
                .outerjoin(ConnectionSecret, ConnectionSecret.connection_id == Connection.id)
                .where(
                    Connection.connector_id == connector_id,
                    Connection.principal_id.in_([principal.id for principal in principals]),
                )
            )
            connections = {row[0].principal_id: (row[0], row[1] is not None) for row in rows}

        accounts = []
        expected_method = PERSONAL_CONNECTION_METHOD if personal else SHARED_CONNECTION_METHOD
        for principal in principals:
            connection, has_secret = connections.get(principal.id, (None, False))
            connected_connection = (
                connection
                if connection is not None
                and connection.method == expected_method
                and connection.status == "connected"
                else None
            )
            configured = not personal or (connected_connection is not None and has_secret)
            enabled = (
                principal.suspended_at is None
                and globally_enabled
                and configured
                and connected_connection is not None
                and connected_connection.enabled
            )
            if principal.suspended_at is not None:
                status = "suspended"
            elif not globally_enabled:
                status = "unavailable"
            elif connection is not None and not configured:
                status = "reconnect"
            elif not configured:
                status = "unconfigured"
            else:
                status = "enabled" if enabled else "disabled"
            accounts.append(
                ConnectorAccount(
                    principal_id=principal.id,
                    display_name=principal.display_name or principal.subject,
                    account_type=principal.account_type,
                    login=(
                        principal.subject
                        if principal.account_type == SERVICE_ACCOUNT_TYPE
                        else None
                    ),
                    configured=configured,
                    enabled=enabled,
                    status=status,
                )
            )
        return accounts, total, current

    async def set_principal_suspended(
        self,
        principal_id: UUID,
        suspended: bool,  # noqa: FBT001 - retained for account-store callers
        *,
        actor_id: UUID | None = None,
    ) -> bool:
        """Suspend or reactivate a principal while preserving administrator access."""
        await self._lock_administrators()
        if actor_id is not None:
            await self.require_administrator(actor_id)
            if actor_id == principal_id:
                raise AccountConflictError("You cannot suspend or reactivate your own account.")
        target = await self.session.get(Principal, principal_id, populate_existing=True)
        if target is None:
            return False
        if suspended:
            await self._protect_last_administrator(target)
        return await self._apply_principal_suspension(principal_id, suspended=suspended)

    async def find_trusted_principal(self, issuer: str, subject: str) -> Principal | None:
        """Resolve a trusted upstream identity to an active OIDC principal."""
        return await self.session.scalar(
            select(Principal)
            .join(TrustedIdentity)
            .where(
                TrustedIdentity.issuer == issuer,
                TrustedIdentity.subject == subject,
                Principal.account_type == OIDC_ACCOUNT_TYPE,
                Principal.suspended_at.is_(None),
            ),
        )

    async def list_trusted_mappings(self) -> list[TrustedIdentity]:
        """List trusted identity mappings in deterministic identity order."""
        return list(
            await self.session.scalars(
                select(TrustedIdentity).order_by(TrustedIdentity.issuer, TrustedIdentity.subject),
            ),
        )

    async def upsert_trusted_mapping(
        self, issuer: str, subject: str, principal_id: UUID
    ) -> TrustedIdentity:
        """Create or redirect a trusted identity mapping to an OIDC principal."""
        oidc_principal = await self.session.scalar(
            select(Principal.id).where(
                Principal.id == principal_id,
                Principal.account_type == OIDC_ACCOUNT_TYPE,
            )
        )
        if oidc_principal is None:
            raise AccountNotFoundError("OIDC account not found.")
        stmt = insert(TrustedIdentity).values(
            issuer=issuer,
            subject=subject,
            principal_id=principal_id,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[TrustedIdentity.issuer, TrustedIdentity.subject],
            set_={"principal_id": principal_id},
        ).returning(TrustedIdentity)
        return (await self.session.execute(stmt)).scalar_one()

    async def delete_trusted_mapping(self, issuer: str, subject: str) -> bool:
        """Delete a trusted identity mapping and report whether it existed."""
        return (
            await self.session.scalar(
                delete(TrustedIdentity)
                .where(TrustedIdentity.issuer == issuer, TrustedIdentity.subject == subject)
                .returning(TrustedIdentity.issuer),
            )
            is not None
        )

    async def create_session(
        self, principal_id: UUID, handle_digest: bytes, csrf_digest: bytes, expires_at: datetime
    ) -> BrowserSession:
        """Create a hashed browser session for an active principal."""
        owner = await self.session.scalar(
            select(Principal.id)
            .where(Principal.id == principal_id, Principal.suspended_at.is_(None))
            .with_for_update(),
        )
        if owner is None:
            raise ValueError("Browser sessions require an active principal.")
        row = BrowserSession(
            principal_id=principal_id,
            handle_digest=handle_digest,
            csrf_digest=csrf_digest,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_session(self, handle_digest: bytes) -> BrowserSession | None:
        """Return an unexpired session belonging to an active principal."""
        return await self.session.scalar(
            select(BrowserSession)
            .join(Principal)
            .where(
                BrowserSession.handle_digest == handle_digest,
                BrowserSession.expires_at > func.now(),
                Principal.suspended_at.is_(None),
            ),
        )

    async def revoke_session(self, handle_digest: bytes) -> bool:
        """Revoke a browser session by its handle digest."""
        result = await self.session.scalar(
            delete(BrowserSession)
            .where(BrowserSession.handle_digest == handle_digest)
            .returning(BrowserSession.handle_digest),
        )
        return result is not None

    async def add_oauth_attempt(  # noqa: PLR0913, PLR0917 - persist the complete OAuth binding
        self,
        state_digest: bytes,
        binding_digest: bytes,
        purpose: str,
        verifier: str,
        nonce_digest: bytes | None,
        expires_at: datetime,
        *,
        principal_id: UUID | None = None,
        connector_id: str | None = None,
        redirect_uri: str | None = None,
    ) -> None:
        """Encrypt and persist a one-time OAuth attempt with contextual binding."""
        binding = oauth_binding(state_digest, binding_digest, purpose, principal_id, connector_id)
        encrypted = self.keyring.encrypt({"verifier": verifier}, binding=binding)
        self.session.add(
            OAuthRecord(
                state_digest=state_digest,
                binding_digest=binding_digest,
                purpose=purpose,
                verifier_ciphertext=encrypted.ciphertext,
                verifier_key_id=encrypted.key_id,
                nonce_digest=nonce_digest,
                expires_at=expires_at,
                principal_id=principal_id,
                connector_id=connector_id,
                redirect_uri=redirect_uri,
            ),
        )
        await self.session.flush()

    async def consume_oauth_attempt(
        self,
        state_digest: bytes,
        binding_digest: bytes,
        purpose: str,
        *,
        principal_id: UUID | None = None,
        connector_id: str | None = None,
    ) -> OAuthAttempt | None:
        """Atomically consume and decrypt a matching unexpired OAuth attempt."""
        row = await self.session.scalar(
            delete(OAuthRecord)
            .where(
                OAuthRecord.state_digest == state_digest,
                OAuthRecord.binding_digest == binding_digest,
                OAuthRecord.purpose == purpose,
                OAuthRecord.expires_at > func.now(),
                OAuthRecord.principal_id.is_not_distinct_from(principal_id),
                OAuthRecord.connector_id.is_not_distinct_from(connector_id),
            )
            .returning(OAuthRecord),
        )
        if row is None:
            return None
        binding = oauth_binding(state_digest, binding_digest, purpose, principal_id, connector_id)
        payload = self.keyring.decrypt(
            row.verifier_ciphertext,
            key_id=row.verifier_key_id,
            binding=binding,
        )
        verifier = payload.get("verifier")
        if not isinstance(verifier, str):
            raise SecretUnavailableError("The stored OAuth attempt could not be verified.")
        return OAuthAttempt(
            purpose=row.purpose,
            expires_at=row.expires_at,
            verifier=verifier,
            nonce_digest=row.nonce_digest,
            principal_id=row.principal_id,
            connector_id=row.connector_id,
            redirect_uri=row.redirect_uri,
        )

    async def cleanup_auth_state(self) -> None:
        """Delete expired OAuth attempts and browser sessions."""
        await self.session.execute(delete(OAuthRecord).where(OAuthRecord.expires_at <= func.now()))
        await self.session.execute(
            delete(BrowserSession).where(BrowserSession.expires_at <= func.now()),
        )
