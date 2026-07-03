from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.connections import resolve_global_default_connection
from branespace.app.services.connections.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
)
from branespace.kernel.ports.secrets import SecretVault

from .dtos import RuntimeConnection, RuntimeConnectionResolutionError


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
        except ConnectionContractResolutionError as exc:
            raise RuntimeConnectionResolutionError("connection unavailable") from exc

        if resolved_type.plugin_id != self._selected_provider_plugin_id:
            raise RuntimeConnectionResolutionError(
                "connection type not owned by selected provider plugin"
            )

        default = resolve_global_default_connection(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            connection_type_id=connection_type_id,
        )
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
