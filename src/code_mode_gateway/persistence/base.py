"""Provide shared session and encryption dependencies to persistence stores."""

from sqlalchemy.ext.asyncio import AsyncSession

from code_mode_gateway.persistence.crypto import FernetKeyring, SecretUnavailableError


class StoreBase:
    """Hold the transactional session and optional secret keyring for stores."""

    def __init__(self, session: AsyncSession, keyring: FernetKeyring | None = None) -> None:
        """Initialize a store with its database session and optional keyring."""
        self.session = session
        self._keyring = keyring

    @property
    def keyring(self) -> FernetKeyring:
        """Return the configured keyring or fail closed when unavailable."""
        if self._keyring is None:
            raise SecretUnavailableError("The Fernet keyring is unavailable.")
        return self._keyring
