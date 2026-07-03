from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound, SecretVault, SecretVaultError


class RuntimeConnectionResolutionError(RuntimeError):
    """Raised when an invocation-scoped runtime connection cannot be used."""


@dataclass(frozen=True)
class RuntimeConnection:
    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    settings: Mapping[str, Any]
    _secret_refs: Mapping[str, str] = field(repr=False)
    _vault: SecretVault = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", freeze_json_like(to_json_compatible(self.settings)))
        object.__setattr__(self, "_secret_refs", MappingProxyType(dict(self._secret_refs)))

    def require_secret(self, requirement_name: str) -> SecretValue:
        try:
            raw_ref = self._secret_refs[requirement_name]
        except KeyError:
            raise RuntimeConnectionResolutionError("secret requirement missing") from None
        try:
            secret_ref = SecretRef.parse(raw_ref)
        except SecretRefValidationError:
            raise RuntimeConnectionResolutionError("secret ref unavailable") from None
        try:
            return self._vault.read_secret(secret_ref)
        except SecretNotFound:
            raise RuntimeConnectionResolutionError("secret value not found") from None
        except SecretVaultError:
            raise RuntimeConnectionResolutionError("secret backend unavailable") from None
