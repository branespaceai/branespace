from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.persistence.storage import (
    plugin_configuration_storage,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.capabilities.catalog import (
    CapabilityCatalog,
    CapabilityDeclaration,
    CapabilityDeclarationDirection,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    DeclaredPluginConnectionType,
    DeclaredPluginConnectionTypeCatalog,
)
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContract,
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchema,
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
    ActivatedCapabilityDeclarationResult,
    ActivatedContractSourceConflictResult,
    ActivatedContractSourceErrorResult,
    ActivatedPluginConnectionTypeResult,
    ActivatedPluginContractCatalogResult,
    ActivatedPluginContractDeclarationResult,
    ActivatedPluginResult,
    ActivatedPluginSettingsSchemaResult,
)


def list_activated_plugin_contracts(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    database=None,
    storage_provider=None,
    storage_session=None,
) -> ActivatedPluginContractCatalogResult:
    """Read detached contracts; an explicit session belongs to the caller's snapshot/writer."""
    if sum(value is not None for value in (database, storage_provider, storage_session)) > 1:
        raise ValueError("activated contract storage is ambiguous")
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error, activation_statuses, activation_error = _activation_facts(
        app_home,
        database=database,
        storage_provider=storage_provider,
        storage_session=storage_session,
    )
    activation_candidates = discover_activation_manifest_candidates(discovery)

    if lifecycle_error is None and activation_error is None:
        activated_plugins = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )
    else:
        activated_plugins = ()

    activated_manifests = tuple(record.manifest for record in activated_plugins)
    contract_catalog = DeclaredPluginContractCatalog.from_manifests(activated_manifests)
    contracts = tuple(sorted(contract_catalog.declarations(), key=contract_declaration_sort_key))
    capability_catalog = CapabilityCatalog.from_manifests(activated_manifests)
    capabilities = tuple(
        sorted(capability_catalog.declarations(), key=capability_declaration_sort_key)
    )
    capability_provided_count = sum(
        1
        for declaration in capabilities
        if declaration.direction is CapabilityDeclarationDirection.PROVIDES
    )
    capability_required_count = sum(
        1
        for declaration in capabilities
        if declaration.direction is CapabilityDeclarationDirection.REQUIRES
    )
    settings_catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(activated_manifests)
    connection_type_catalog = DeclaredPluginConnectionTypeCatalog.from_manifests(
        activated_manifests
    )

    return ActivatedPluginContractCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        lifecycle_record_count=len(lifecycle_records),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
        activated_plugin_count=len(activated_plugins),
        activated_plugins=tuple(activated_plugin_result(record) for record in activated_plugins),
        declared_contract_count=len(contracts),
        brane_type_count=contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE),
        relation_type_count=contract_catalog.count_for_kind(PluginContractKind.RELATION_TYPE),
        event_type_count=contract_catalog.count_for_kind(PluginContractKind.EVENT_TYPE),
        projection_count=contract_catalog.count_for_kind(PluginContractKind.PROJECTION),
        stream_count=contract_catalog.count_for_kind(PluginContractKind.STREAM),
        contracts=tuple(plugin_contract_declaration_result(item) for item in contracts),
        capability_declared_count=len(capabilities),
        capability_provided_count=capability_provided_count,
        capability_required_count=capability_required_count,
        capabilities=tuple(
            capability_declaration_result(declaration) for declaration in capabilities
        ),
        settings_schema_count=settings_catalog.count(),
        settings_schemas=tuple(
            plugin_settings_schema_result(schema) for schema in settings_catalog.schemas()
        ),
        connection_type_count=connection_type_catalog.count(),
        connection_types=tuple(
            plugin_connection_type_result(connection_type)
            for connection_type in connection_type_catalog.connection_types()
        ),
    )


def _activation_facts(home, *, database, storage_provider, storage_session):
    if database is not None:
        raise TypeError("Plugin catalogs require a storage session, not a native connection.")
    try:
        if storage_session is not None:
            return _session_activation_facts(storage_session)
        provider = plugin_configuration_storage(home, storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            facts = _session_activation_facts(session)
        return facts
    except Exception:
        # Neither a partial list nor adapter diagnostics are a usable catalog.
        return (), "selected storage unavailable", {}, "selected storage unavailable"


def _session_activation_facts(session):
    records = session.lifecycle.list_records()
    events = session.events.list_events_by_type(
        event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
    )
    return records, None, activation_statuses_from_events(events), None


def activated_plugin_result(record: ActivatedPluginManifest) -> ActivatedPluginResult:
    return ActivatedPluginResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        manifest_path=record.manifest_path,
        manifest_digest=record.manifest_digest,
    )


def contract_declaration_sort_key(
    declaration: DeclaredPluginContract,
) -> tuple[str, str, str]:
    return (
        declaration.kind.value,
        declaration.contract_name,
        declaration.plugin_id,
    )


def plugin_contract_declaration_result(
    declaration: DeclaredPluginContract,
) -> ActivatedPluginContractDeclarationResult:
    return ActivatedPluginContractDeclarationResult(
        kind=declaration.kind.value,
        contract_name=declaration.contract_name,
        plugin_id=declaration.plugin_id,
    )


def capability_declaration_sort_key(
    declaration: CapabilityDeclaration,
) -> tuple[str, str, str]:
    return (
        declaration.capability_name,
        declaration.direction.value,
        declaration.plugin_id,
    )


def capability_declaration_result(
    declaration: CapabilityDeclaration,
) -> ActivatedCapabilityDeclarationResult:
    return ActivatedCapabilityDeclarationResult(
        capability_name=declaration.capability_name,
        plugin_id=declaration.plugin_id,
        direction=declaration.direction.value,
        risk_class=None if declaration.risk_class is None else declaration.risk_class.value,
    )


def plugin_settings_schema_result(
    schema: DeclaredPluginSettingsSchema,
) -> ActivatedPluginSettingsSchemaResult:
    return ActivatedPluginSettingsSchemaResult(
        plugin_id=schema.plugin_id,
        schema=to_settings_schema_dict(schema.schema),
    )


def plugin_connection_type_result(
    connection_type: DeclaredPluginConnectionType,
) -> ActivatedPluginConnectionTypeResult:
    return ActivatedPluginConnectionTypeResult(
        plugin_id=connection_type.plugin_id,
        connection_type_id=connection_type.connection_type_id,
        display_name=connection_type.display_name,
        aliases=connection_type.aliases,
        settings_schema=to_settings_schema_dict(connection_type.settings_schema),
        secret_requirements={
            name: dict(requirement)
            for name, requirement in connection_type.secret_requirements.items()
        },
        advertised_roles=connection_type.advertised_roles,
        default_recommended=connection_type.default_recommended,
        digest=connection_type.digest,
    )


def to_settings_schema_dict(schema: Any) -> dict[str, Any]:
    compatible_schema = to_json_compatible(schema)
    if not isinstance(compatible_schema, dict):
        return {}
    return compatible_schema


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[ActivatedContractSourceErrorResult, ...]:
    return tuple(
        ActivatedContractSourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[ActivatedContractSourceConflictResult, ...]:
    return tuple(
        ActivatedContractSourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
