from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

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


class ActivatedContractSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: ActivatedContractSourceErrorProjection,
    ) -> ActivatedContractSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class ActivatedContractSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: ActivatedContractSourceConflictProjection,
    ) -> ActivatedContractSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class ActivatedPluginResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str

    @classmethod
    def from_projection(
        cls,
        plugin: ActivatedPluginProjection,
    ) -> ActivatedPluginResponse:
        return cls(
            plugin_id=plugin.plugin_id,
            name=plugin.name,
            version=plugin.version,
            manifest_path=plugin.manifest_path,
            manifest_digest=plugin.manifest_digest,
        )


class ActivatedCapabilityDeclarationResponse(BaseModel):
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None

    @classmethod
    def from_projection(
        cls,
        capability: ActivatedCapabilityDeclarationProjection,
    ) -> ActivatedCapabilityDeclarationResponse:
        return cls(
            capability_name=capability.capability_name,
            plugin_id=capability.plugin_id,
            direction=capability.direction,
            risk_class=capability.risk_class,
        )


class ActivatedPluginContractDeclarationResponse(BaseModel):
    kind: str
    contract_name: str
    plugin_id: str

    @classmethod
    def from_projection(
        cls,
        contract: ActivatedPluginContractDeclarationProjection,
    ) -> ActivatedPluginContractDeclarationResponse:
        return cls(
            kind=contract.kind,
            contract_name=contract.contract_name,
            plugin_id=contract.plugin_id,
        )


class ActivatedPluginSettingsSchemaResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plugin_id: str
    settings_schema: dict[str, Any] = Field(alias="schema")

    @classmethod
    def from_projection(
        cls,
        schema: ActivatedPluginSettingsSchemaProjection,
    ) -> ActivatedPluginSettingsSchemaResponse:
        return cls(plugin_id=schema.plugin_id, settings_schema=schema.schema)


class ActivatedPluginConnectionTypeResponse(BaseModel):
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str

    @classmethod
    def from_projection(
        cls,
        connection_type: ActivatedPluginConnectionTypeProjection,
    ) -> ActivatedPluginConnectionTypeResponse:
        return cls(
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


class ActivatedPluginContractCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[ActivatedContractSourceErrorResponse, ...]
    source_conflicts: tuple[ActivatedContractSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    activated_plugin_count: int
    activated_plugins: tuple[ActivatedPluginResponse, ...]
    declared_contract_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    contracts: tuple[ActivatedPluginContractDeclarationResponse, ...]
    capability_declared_count: int
    capability_provided_count: int
    capability_required_count: int
    capabilities: tuple[ActivatedCapabilityDeclarationResponse, ...]
    settings_schema_count: int
    settings_schemas: tuple[ActivatedPluginSettingsSchemaResponse, ...]
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: ActivatedPluginContractCatalogProjection,
    ) -> ActivatedPluginContractCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                ActivatedContractSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                ActivatedContractSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            activation_error=projection.activation_error,
            activated_plugin_count=projection.activated_plugin_count,
            activated_plugins=tuple(
                ActivatedPluginResponse.from_projection(plugin)
                for plugin in projection.activated_plugins
            ),
            declared_contract_count=projection.declared_contract_count,
            brane_type_count=projection.brane_type_count,
            relation_type_count=projection.relation_type_count,
            event_type_count=projection.event_type_count,
            projection_count=projection.projection_count,
            stream_count=projection.stream_count,
            contracts=tuple(
                ActivatedPluginContractDeclarationResponse.from_projection(contract)
                for contract in projection.contracts
            ),
            capability_declared_count=projection.capability_declared_count,
            capability_provided_count=projection.capability_provided_count,
            capability_required_count=projection.capability_required_count,
            capabilities=tuple(
                ActivatedCapabilityDeclarationResponse.from_projection(capability)
                for capability in projection.capabilities
            ),
            settings_schema_count=projection.settings_schema_count,
            settings_schemas=tuple(
                ActivatedPluginSettingsSchemaResponse.from_projection(schema)
                for schema in projection.settings_schemas
            ),
            connection_type_count=projection.connection_type_count,
            connection_types=tuple(
                ActivatedPluginConnectionTypeResponse.from_projection(connection_type)
                for connection_type in projection.connection_types
            ),
        )
