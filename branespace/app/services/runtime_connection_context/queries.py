from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.app.services.connections import (
    ConnectionQueryError,
    resolve_global_default_connection,
)
from branespace.app.services.connections.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
)
from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound, SecretVault, SecretVaultError

from .dtos import RuntimeConnectionResolutionError


@dataclass(frozen=True)
class RuntimeConnection:
    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    settings: Mapping[str, Any]
    _secret_refs: Mapping[str, str] = field(repr=False, compare=False)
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


class ProviderInvocationContext:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        selected_provider_plugin_id: str,
        vault: SecretVault,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._selected_provider_plugin_id = selected_provider_plugin_id
        self._vault = vault

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        try:
            resolved_type = resolve_activated_connection_type(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
            )
        except ConnectionContractResolutionError:
            raise RuntimeConnectionResolutionError("connection unavailable") from None

        if resolved_type.plugin_id != self._selected_provider_plugin_id:
            raise RuntimeConnectionResolutionError(
                "connection type not owned by selected provider plugin"
            )

        try:
            default = resolve_global_default_connection(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
            )
        except ConnectionQueryError:
            raise RuntimeConnectionResolutionError("connection unavailable") from None
        if not default.available or default.connection is None:
            if default.default_connection_id is None:
                raise RuntimeConnectionResolutionError("default connection missing")
            raise RuntimeConnectionResolutionError("default connection unavailable")

        connection = default.connection
        return RuntimeConnection(
            connection_id=connection.connection_id,
            connection_type_id=connection.connection_type_id,
            declaring_plugin_id=connection.declaring_plugin_id,
            settings=connection.settings,
            _secret_refs=connection.secret_refs,
            _vault=self._vault,
        )
