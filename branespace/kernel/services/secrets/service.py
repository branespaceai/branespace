from __future__ import annotations

from typing import Any

from branespace.kernel.domain.secrets import SecretRef
from branespace.kernel.ports.secrets import SecretVault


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
