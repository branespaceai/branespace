from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)


class SecretVaultError(RuntimeError):
    """Base class for sanitized secret vault failures."""


class SecretBackendUnavailable(SecretVaultError):
    """Raised when a secret backend cannot service a namespace."""


class SecretBackendPreconditionUnavailable(SecretBackendUnavailable):
    """Unavailable before this vault call entered any credential mutation.

    This says nothing about earlier calls or the enclosing operation's outcome.
    It is not permission to retry an enclosing operation automatically.
    """


class SecretNamespaceReadOnly(SecretVaultError):
    """Raised when a mutation is attempted against a read-only namespace."""


class SecretNotFound(SecretVaultError):
    """Raised when a secret ref or backend configuration is not present."""


class SecretVault(Protocol):
    def has_secret(self, secret_ref: SecretRef) -> bool: ...

    def read_secret(self, secret_ref: SecretRef) -> SecretValue: ...

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def delete_secret(self, secret_ref: SecretRef) -> None: ...
