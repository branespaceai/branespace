from __future__ import annotations

from typing import Any

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretVault


class SecretService:
    def __init__(self, *, vault: SecretVault) -> None:
        self._vault = vault

    def normalize_ref(self, value: Any) -> SecretRef:
        if isinstance(value, SecretRef):
            return value
        if isinstance(value, str):
            return SecretRef.parse(value)
        return SecretRef.from_settings_value(value)

    def has_secret(self, value: Any) -> bool:
        return self._vault.has_secret(self.normalize_ref(value))

    def normalize_secret_value(self, value: SecretValue | str) -> SecretValue:
        if isinstance(value, SecretValue):
            return value
        return SecretValue(value)

    def store_secret(self, value: Any, secret_value: SecretValue | str) -> SecretRef:
        secret_ref = self.normalize_ref(value)
        self._vault.store_secret(secret_ref, self.normalize_secret_value(secret_value))
        return secret_ref

    def update_secret(self, value: Any, secret_value: SecretValue | str) -> SecretRef:
        secret_ref = self.normalize_ref(value)
        self._vault.update_secret(secret_ref, self.normalize_secret_value(secret_value))
        return secret_ref

    def delete_secret(self, value: Any) -> SecretRef:
        secret_ref = self.normalize_ref(value)
        self._vault.delete_secret(secret_ref)
        return secret_ref
