from __future__ import annotations

import os

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendUnavailable,
    SecretNamespaceReadOnly,
    SecretNotFound,
)


class EnvironmentSecretVault:
    namespace = "env"

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_namespace(secret_ref)
        return bool(os.environ.get(secret_ref.name))

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._require_namespace(secret_ref)
        value = os.environ.get(secret_ref.name)
        if not value:
            raise SecretNotFound("secret ref is not configured")
        return SecretValue(value)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def _require_namespace(self, secret_ref: SecretRef) -> None:
        if secret_ref.namespace != self.namespace:
            raise SecretBackendUnavailable(f"secret backend is unavailable: {secret_ref.namespace}")

    def _raise_read_only(self) -> None:
        raise SecretNamespaceReadOnly(f"secret namespace is read-only: {self.namespace}")
