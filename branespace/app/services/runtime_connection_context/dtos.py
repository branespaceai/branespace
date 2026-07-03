from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound, SecretVault, SecretVaultError


class RuntimeConnectionResolutionError(RuntimeError):
    """Raised when an invocation-scoped runtime connection cannot be used."""


@dataclass(frozen=True)
class RuntimeConnection:
    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    vault: SecretVault

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))
        object.__setattr__(self, "secret_refs", MappingProxyType(dict(self.secret_refs)))

    def require_secret(self, requirement_name: str) -> SecretValue:
        try:
            raw_ref = self.secret_refs[requirement_name]
        except KeyError as exc:
            raise RuntimeConnectionResolutionError("secret requirement missing") from exc
        try:
            return self.vault.read_secret(SecretRef.parse(raw_ref))
        except SecretNotFound as exc:
            raise RuntimeConnectionResolutionError("secret value not found") from exc
        except SecretVaultError as exc:
            raise RuntimeConnectionResolutionError("secret backend unavailable") from exc
