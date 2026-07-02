from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.activated_plugin_contracts import (
    ActivatedPluginContractCatalogResult,
    list_activated_plugin_contracts,
)
from branespace.surfaces.http.contracts.activated_plugin_contracts import (
    ActivatedCapabilityDeclarationProjection,
    ActivatedContractSourceConflictProjection,
    ActivatedContractSourceErrorProjection,
    ActivatedPluginConnectionTypeProjection,
    ActivatedPluginContractCatalogProjection,
    ActivatedPluginContractDeclarationProjection,
    ActivatedPluginProjection,
    ActivatedPluginSettingsSchemaProjection,
)


class AppActivatedPluginContractReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_activated_plugin_contracts(self) -> ActivatedPluginContractCatalogProjection:
        return activated_plugin_contract_catalog_projection_from_result(
            list_activated_plugin_contracts(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        )


def activated_plugin_contract_catalog_projection_from_result(
    result: ActivatedPluginContractCatalogResult,
) -> ActivatedPluginContractCatalogProjection:
    return ActivatedPluginContractCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            ActivatedContractSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            ActivatedContractSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        lifecycle_record_count=result.lifecycle_record_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        activated_plugin_count=result.activated_plugin_count,
        activated_plugins=tuple(
            ActivatedPluginProjection(
                plugin_id=plugin.plugin_id,
                name=plugin.name,
                version=plugin.version,
                manifest_path=plugin.manifest_path,
                manifest_digest=plugin.manifest_digest,
            )
            for plugin in result.activated_plugins
        ),
        declared_contract_count=result.declared_contract_count,
        brane_type_count=result.brane_type_count,
        relation_type_count=result.relation_type_count,
        event_type_count=result.event_type_count,
        projection_count=result.projection_count,
        stream_count=result.stream_count,
        contracts=tuple(
            ActivatedPluginContractDeclarationProjection(
                kind=contract.kind,
                contract_name=contract.contract_name,
                plugin_id=contract.plugin_id,
            )
            for contract in result.contracts
        ),
        capability_declared_count=result.capability_declared_count,
        capability_provided_count=result.capability_provided_count,
        capability_required_count=result.capability_required_count,
        capabilities=tuple(
            ActivatedCapabilityDeclarationProjection(
                capability_name=capability.capability_name,
                plugin_id=capability.plugin_id,
                direction=capability.direction,
                risk_class=capability.risk_class,
            )
            for capability in result.capabilities
        ),
        settings_schema_count=result.settings_schema_count,
        settings_schemas=tuple(
            ActivatedPluginSettingsSchemaProjection(
                plugin_id=schema.plugin_id,
                schema=schema.schema,
            )
            for schema in result.settings_schemas
        ),
        connection_type_count=result.connection_type_count,
        connection_types=tuple(
            ActivatedPluginConnectionTypeProjection(
                plugin_id=connection_type.plugin_id,
                connection_type_id=connection_type.connection_type_id,
                display_name=connection_type.display_name,
                aliases=connection_type.aliases,
                settings_schema=connection_type.settings_schema,
                secret_requirements=connection_type.secret_requirements,
                advertised_roles=connection_type.advertised_roles,
                default_recommended=connection_type.default_recommended,
                digest=connection_type.digest,
            )
            for connection_type in result.connection_types
        ),
    )
