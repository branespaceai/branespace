from __future__ import annotations

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable


class EmptySecretVault:
    """Bootstrap stub for secret refs before real vault storage exists."""

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return False

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        raise_unavailable(secret_ref)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise_unavailable(secret_ref)

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise_unavailable(secret_ref)

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise_unavailable(secret_ref)


def raise_unavailable(secret_ref: SecretRef) -> None:
    raise SecretBackendUnavailable(f"secret backend is unavailable: {secret_ref.namespace}")
