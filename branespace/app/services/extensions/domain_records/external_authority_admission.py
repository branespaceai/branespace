from __future__ import annotations

import hmac
from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    PluginRuntimeLoadingResult,
    _ExactProviderRuntimeRouteSeal,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    ResolvedConnectionType,
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionRecordResult
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection_in_session,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    domain_record_authority_declaration_digest,
    domain_record_declaration_set_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    domain_record_declaration_digest,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    validate_scope_digest,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.substrate.secrets import SecretVault

from .authority import (
    ResolvedDomainRecordAuthority,
    core_local_record_storage,
    resolve_domain_record_authority,
)
from .catalog import ActivatedDomainRecordType, list_activated_domain_record_types
from .external_authority_values import (
    _UNAVAILABLE_REASON,
    ExternalDomainRecordDeclarationCoordinate,
    ExternalDomainRecordScopeInputs,
    ExternalDomainRecordScopeResolver,
    _AuthorityModeEvidenceFailure,
    _AuthoritySelectionDenied,
    _ConnectionTypeEvidenceFailure,
    _ExternalDomainRecordCatalogEvidence,
    _ExternalDomainRecordRoutePreseal,
    _ExternalDomainRecordRuntimeDescriptorEvidence,
    _RouteInspectionFailure,
)


def resolve_external_domain_record_scope(
    *,
    inputs: ExternalDomainRecordScopeInputs,
    settings_revision: str,
    connection: ConnectionRecord,
) -> DomainRecordExternalAuthorityScope:
    """Build the exact grant scope with the shared connection-binding digest."""

    if type(inputs) is not ExternalDomainRecordScopeInputs:
        raise TypeError("external domain-record scope inputs are invalid.")
    if type(connection) is not ConnectionRecord:
        raise TypeError("external domain-record connection binding is invalid.")
    return DomainRecordExternalAuthorityScope.from_parts(
        declaring_plugin_id=inputs.declaring_plugin_id,
        plugin_version=inputs.plugin_version,
        manifest_digest=inputs.manifest_digest,
        runtime_artifact_revision=inputs.runtime_artifact_revision,
        settings_revision=settings_revision,
        mode_id=inputs.mode_id,
        provider_id=inputs.provider_id,
        provider_plugin_id=inputs.provider_plugin_id,
        connection_type_id=inputs.connection_type_id,
        connection_type_digest=inputs.connection_type_digest,
        connection_binding_digest=connection_binding_digest(connection),
        authority_declaration_digest=inputs.authority_declaration_digest,
        record_declaration_set_digest=inputs.record_declaration_set_digest,
    )


def _selected_external_domain_record_authority(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    authority_mode_id: str,
    storage_session=None,
) -> tuple[ResolvedDomainRecordAuthority, tuple[ActivatedDomainRecordType, ...]]:
    catalog = list_activated_domain_record_types(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        storage_session=storage_session,
    )
    records = tuple(item for item in catalog if item.declaring_plugin_id == declaring_plugin_id)
    if not records:
        raise ValueError
    selected = resolve_domain_record_authority(
        app_home=app_home,
        activated=records[0],
        storage_session=storage_session,
    )
    if (
        not selected.is_external
        or selected.mode.id != authority_mode_id
        or selected.settings_revision is None
    ):
        raise _AuthoritySelectionDenied
    return selected, catalog


def _structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    vault: SecretVault,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> tuple[Path, tuple[Path, ...]]:
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(declaring_plugin_id) is not str
        or not declaring_plugin_id
        or type(authority_mode_id) is not str
        or not authority_mode_id
        or vault is None
        or not callable(scope_resolver)
        or isinstance(plugin_source_roots, str | bytes | Path)
    ):
        raise ValueError
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    if not source_roots:
        raise ValueError
    return resolve_home(app_home), source_roots


def _external_record_storage(*, app_home, plugin_source_roots, mounted_runtime):
    publication = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=plugin_source_roots,
    )._publication_metadata
    # Explicit unbound runtime fixtures retain their existing SQLite reader.
    # A published runtime always uses its own captured selected storage.
    if publication is None:
        return None
    return core_local_record_storage(
        app_home,
        mounted_runtime=mounted_runtime,
        source_roots=plugin_source_roots,
    )


def _preseal_external_domain_record_route(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    declaring_plugin_id: str,
    authority_mode_id: str,
    activated_catalog: tuple[ActivatedDomainRecordType, ...] | None = None,
    record_storage=None,
    storage_session=None,
) -> _ExternalDomainRecordRoutePreseal:
    try:
        if activated_catalog is None and storage_session is not None:
            publication = mounted_runtime.loading_result_for_host(
                app_home=app_home,
                source_roots=plugin_source_roots,
            )._publication_metadata
            activated_catalog = list_activated_domain_record_types(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                storage_session=storage_session,
                publication=publication,
            )
        catalog = _catalog_evidence(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            declaring_plugin_id=declaring_plugin_id,
            authority_mode_id=authority_mode_id,
            activated_catalog=activated_catalog,
            storage_session=storage_session,
        )
    except _AuthorityModeEvidenceFailure:
        raise _RouteInspectionFailure("authority_mode") from None
    except _ConnectionTypeEvidenceFailure:
        raise _RouteInspectionFailure("connection") from None
    except Exception:
        raise _RouteInspectionFailure("activation") from None
    runtime_snapshot = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=plugin_source_roots,
    )
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=declaring_plugin_id,
        )
        is not None
    ):
        raise _RouteInspectionFailure(
            "runtime_route",
            scope_inputs=catalog.scope_inputs,
        )
    try:
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=catalog.mode.provider_id,
            provider_plugin_id=declaring_plugin_id,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            contract_steward_plugin_id=(
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID
            ),
            contract_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            contract_digest=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
            require_context=True,
        )
        activation = route._activation
        if (
            activation.plugin_id != declaring_plugin_id
            or activation.manifest_digest != catalog.scope_inputs.manifest_digest
            or activation.runtime_artifact_revision
            != catalog.scope_inputs.runtime_artifact_revision
        ):
            raise ValueError
    except Exception:
        raise _RouteInspectionFailure(
            "runtime_route",
            scope_inputs=catalog.scope_inputs,
        ) from None
    try:
        descriptor = _runtime_descriptor_evidence(
            runtime_snapshot=runtime_snapshot,
            route=route,
            catalog=catalog,
        )
    except Exception:
        raise _RouteInspectionFailure(
            "runtime_descriptor",
            scope_inputs=catalog.scope_inputs,
        ) from None
    try:
        connection_type = resolve_activated_connection_type_in_session(
            app_home,
            plugin_source_roots,
            catalog.scope_inputs.connection_type_id,
            storage_session=storage_session,
        )
        if (
            type(connection_type) is not ResolvedConnectionType
            or connection_type.plugin_id != declaring_plugin_id
            or connection_type.connection_type_id != catalog.scope_inputs.connection_type_id
            or connection_type.digest != catalog.scope_inputs.connection_type_digest
        ):
            raise ValueError
        default = resolve_global_default_connection_in_session(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type.connection_type_id,
            storage_session=storage_session,
        )
        if not default.available or default.connection is None:
            raise ValueError
        connection = _bound_connection(default.connection, storage_session=storage_session)
        if (
            connection.status is not ConnectionStatus.ACTIVE
            or connection.declaring_plugin_id != declaring_plugin_id
            or connection.connection_type_id != connection_type.connection_type_id
            or connection.connection_type_digest != connection_type.digest
        ):
            raise ValueError
    except ConnectionContractResolutionError, ConnectionQueryError, ValueError, TypeError:
        raise _RouteInspectionFailure(
            "connection",
            scope_inputs=catalog.scope_inputs,
        ) from None
    return _ExternalDomainRecordRoutePreseal(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        route=route,
        descriptor=descriptor,
        catalog=catalog,
        connection_type=connection_type,
        connection=connection,
        record_storage=record_storage,
    )


def _catalog_evidence(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    authority_mode_id: str,
    activated_catalog: tuple[ActivatedDomainRecordType, ...] | None = None,
    storage_session=None,
) -> _ExternalDomainRecordCatalogEvidence:
    catalog = (
        list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
        )
        if activated_catalog is None
        else activated_catalog
    )
    records = tuple(item for item in catalog if item.declaring_plugin_id == declaring_plugin_id)
    if not records:
        raise ValueError
    ordered_records = tuple(sorted(records, key=lambda item: item.declaration.record_type_id))
    first = ordered_records[0]
    authority = first.authority
    if (
        authority is None
        or first.plugin_version is None
        or first.manifest_digest is None
        or first.runtime_artifact_revision is None
        or first.authority_digest is None
    ):
        raise ValueError
    for item in ordered_records:
        if (
            item.plugin_version != first.plugin_version
            or item.manifest_digest != first.manifest_digest
            or item.runtime_artifact_revision != first.runtime_artifact_revision
            or item.authority != authority
            or item.authority_digest != first.authority_digest
            or item.declaration_digest
            != domain_record_declaration_digest(
                declaring_plugin_id,
                item.declaration,
            )
        ):
            raise ValueError
    declarations = tuple(item.declaration for item in ordered_records)
    record_set_digest = domain_record_declaration_set_digest(
        declaring_plugin_id,
        declarations,
    )
    authority_digest = domain_record_authority_declaration_digest(
        declaring_plugin_id,
        authority,
        declarations,
    )
    if authority_digest != first.authority_digest:
        raise ValueError
    mode = authority.mode(authority_mode_id)
    if (
        mode is None
        or mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        or mode.provider_id is None
        or mode.connection_type_id is None
    ):
        raise _AuthorityModeEvidenceFailure
    coordinates = tuple(
        ExternalDomainRecordDeclarationCoordinate(
            record_type_id=item.declaration.record_type_id,
            declaration_digest=item.declaration_digest,
        )
        for item in ordered_records
    )
    scope_inputs = ExternalDomainRecordScopeInputs(
        declaring_plugin_id=declaring_plugin_id,
        plugin_version=first.plugin_version,
        manifest_digest=first.manifest_digest,
        runtime_artifact_revision=first.runtime_artifact_revision,
        mode_id=mode.id,
        provider_id=mode.provider_id,
        provider_plugin_id=declaring_plugin_id,
        data_egress_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
        connection_type_id=mode.connection_type_id,
        connection_type_digest=_connection_type_digest(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_id=mode.connection_type_id,
            storage_session=storage_session,
        ),
        authority_declaration_digest=authority_digest,
        record_declaration_set_digest=record_set_digest,
        record_declarations=coordinates,
    )
    declarations_by_identity = {
        (coordinate.record_type_id, coordinate.declaration_digest): declaration
        for coordinate, declaration in zip(coordinates, declarations, strict=True)
    }
    return _ExternalDomainRecordCatalogEvidence(
        records=ordered_records,
        declarations=declarations,
        declarations_by_identity=declarations_by_identity,
        authority=authority,
        mode=mode,
        scope_inputs=scope_inputs,
    )


def _connection_type_digest(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    declaring_plugin_id: str,
    connection_type_id: str,
    storage_session=None,
) -> str:
    try:
        resolved = resolve_activated_connection_type_in_session(
            app_home,
            plugin_source_roots,
            connection_type_id,
            storage_session=storage_session,
        )
        if (
            type(resolved) is not ResolvedConnectionType
            or resolved.plugin_id != declaring_plugin_id
            or resolved.connection_type_id != connection_type_id
        ):
            raise ValueError
        return resolved.digest
    except Exception:
        raise _ConnectionTypeEvidenceFailure from None


def _runtime_descriptor_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ExactProviderRuntimeRouteSeal,
    catalog: _ExternalDomainRecordCatalogEvidence,
) -> _ExternalDomainRecordRuntimeDescriptorEvidence:
    runtime_authorities = object.__getattribute__(
        runtime_snapshot,
        "domain_record_external_authorities",
    )
    load_authorities = object.__getattribute__(
        route._load_result,
        "_domain_record_external_authorities",
    )
    if type(runtime_authorities) is not tuple or type(load_authorities) is not tuple:
        raise ValueError
    expected = (
        catalog.scope_inputs.mode_id,
        catalog.scope_inputs.provider_id,
        catalog.scope_inputs.provider_plugin_id,
        catalog.scope_inputs.data_egress_class,
        catalog.scope_inputs.connection_type_id,
    )
    matching = tuple(
        (index, item)
        for index, item in enumerate(runtime_authorities)
        if type(item) is DomainRecordExternalAuthorityDescriptor
        and (item.mode_id, item.provider_id) == expected[:2]
    )
    if len(matching) != 1:
        raise ValueError
    runtime_index, descriptor = matching[0]
    snapshot = _descriptor_snapshot(descriptor)
    if snapshot != expected:
        raise ValueError
    load_matches = tuple(
        (index, item)
        for index, item in enumerate(load_authorities)
        if type(item) is DomainRecordExternalAuthorityDescriptor
        and (item.mode_id, item.provider_id) == expected[:2]
    )
    if len(load_matches) != 1 or load_matches[0][1] is not descriptor:
        raise ValueError
    return _ExternalDomainRecordRuntimeDescriptorEvidence(
        descriptor=descriptor,
        descriptor_snapshot=snapshot,
        runtime_authorities=runtime_authorities,
        runtime_index=runtime_index,
        load_authorities=load_authorities,
        load_index=load_matches[0][0],
    )


def _descriptor_snapshot(
    descriptor: DomainRecordExternalAuthorityDescriptor,
) -> tuple[str, str, str, str, str]:
    return (
        descriptor.mode_id,
        descriptor.provider_id,
        descriptor.provider_plugin_id,
        descriptor.data_egress_class,
        descriptor.connection_type_id,
    )


def _connection_record(result: ConnectionRecordResult) -> ConnectionRecord:
    if type(result) is not ConnectionRecordResult:
        raise TypeError
    return ConnectionRecord(
        connection_id=result.connection_id,
        display_name=result.display_name,
        connection_type_id=result.connection_type_id,
        declaring_plugin_id=result.declaring_plugin_id,
        connection_type_digest=result.connection_type_digest,
        status=ConnectionStatus(result.status),
        settings=result.settings,
        secret_refs=result.secret_refs,
        created_at=result.created_at,
        updated_at=result.updated_at,
        disabled_at=result.disabled_at,
        deleted_at=result.deleted_at,
    )


def _bound_connection(result, *, storage_session):
    connection = _connection_record(result)
    current, _ = storage_session.connections.get_active_with_event_revision(
        connection.connection_id
    )
    if current != connection:
        raise ValueError("Connection authority changed.")
    return connection


def _scope_from_preseal(
    preseal: _ExternalDomainRecordRoutePreseal,
    *,
    settings_revision: str,
    scope_resolver: ExternalDomainRecordScopeResolver,
) -> DomainRecordExternalAuthorityScope:
    expected = resolve_external_domain_record_scope(
        inputs=preseal.catalog.scope_inputs,
        settings_revision=settings_revision,
        connection=preseal.connection,
    )
    resolved = scope_resolver(
        inputs=preseal.catalog.scope_inputs,
        settings_revision=settings_revision,
        connection=preseal.connection,
    )
    if type(resolved) is not DomainRecordExternalAuthorityScope or resolved != expected:
        raise ValueError
    return resolved


def _authority_coordinate(
    scope: DomainRecordExternalAuthorityScope,
) -> Mapping[str, Any]:
    return {
        key: value
        for key, value in scope.payload.items()
        if key not in {"schema_version", "operations"}
    }


def _matches_expected_inspection_scope(
    expected_authority_scope_digest: Any,
    *,
    scope: DomainRecordExternalAuthorityScope,
) -> bool:
    if type(expected_authority_scope_digest) is not str:
        return False
    try:
        expected = validate_scope_digest(expected_authority_scope_digest)
    except Exception:
        return False
    return hmac.compare_digest(expected, scope.digest)


def _provider_record_declarations(
    preseal: _ExternalDomainRecordRoutePreseal,
) -> tuple[Mapping[str, str], ...]:
    return tuple(
        {
            "record_type_id": item.record_type_id,
            "declaration_digest": item.declaration_digest,
        }
        for item in preseal.catalog.scope_inputs.record_declarations
    )


def _required_secrets_present(
    preseal: _ExternalDomainRecordRoutePreseal,
    *,
    vault: SecretVault,
) -> bool:
    try:
        for requirement_name in sorted(preseal.connection_type.required_secret_names):
            raw_ref = preseal.connection.secret_refs[requirement_name]
            if not vault.has_secret(SecretRef.parse(raw_ref)):
                return False
        return True
    except Exception:
        return False


def _revalidate_preseal(
    *,
    mounted_runtime: MountedPluginRuntime,
    preseal: _ExternalDomainRecordRoutePreseal,
) -> None:
    runtime_snapshot = mounted_runtime.loading_result_for_host(
        app_home=preseal.app_home,
        source_roots=preseal.plugin_source_roots,
    )
    descriptor = preseal.descriptor
    if (
        runtime_snapshot is not preseal.runtime_snapshot
        or runtime_admission_unavailable_reason(
            preseal.runtime_snapshot,
            caller_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
        )
        is not None
        or object.__getattribute__(
            preseal.runtime_snapshot,
            "domain_record_external_authorities",
        )
        is not descriptor.runtime_authorities
        or descriptor.runtime_authorities[descriptor.runtime_index] is not descriptor.descriptor
        or object.__getattribute__(
            preseal.route._load_result,
            "_domain_record_external_authorities",
        )
        is not descriptor.load_authorities
        or descriptor.load_authorities[descriptor.load_index] is not descriptor.descriptor
        or _descriptor_snapshot(descriptor.descriptor) != descriptor.descriptor_snapshot
    ):
        raise RuntimeError(_UNAVAILABLE_REASON)
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=preseal.runtime_snapshot,
        seal=preseal.route,
    )


def _current_invocation_state(
    *,
    mounted_runtime: MountedPluginRuntime,
    preseal: _ExternalDomainRecordRoutePreseal,
    scope: DomainRecordExternalAuthorityScope,
    scope_resolver: ExternalDomainRecordScopeResolver,
    vault: SecretVault,
) -> Literal["ready", "denied", "unavailable"]:
    try:
        # Vault and injected scope callbacks run before the database snapshot.
        # Their side effects must be visible to the final authority read.
        candidate = _scope_from_preseal(
            preseal,
            settings_revision=scope.payload["settings_revision"],
            scope_resolver=scope_resolver,
        )
        if candidate != scope or not _required_secrets_present(preseal, vault=vault):
            return "denied"
        storage = preseal.record_storage
        with nullcontext(None) if storage is None else storage.snapshot() as session:
            return _current_database_invocation_state(
                mounted_runtime=mounted_runtime,
                preseal=preseal,
                scope=scope,
                storage_session=session,
            )
    except Exception:
        return "unavailable"


def _current_database_invocation_state(*, mounted_runtime, preseal, scope, storage_session):
    try:
        _revalidate_preseal(mounted_runtime=mounted_runtime, preseal=preseal)
        current_catalog = _catalog_evidence(
            app_home=preseal.app_home,
            plugin_source_roots=preseal.plugin_source_roots,
            declaring_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
            authority_mode_id=preseal.catalog.scope_inputs.mode_id,
            storage_session=storage_session,
        )
        if (
            current_catalog.scope_inputs != preseal.catalog.scope_inputs
            or current_catalog.records != preseal.catalog.records
            or current_catalog.declarations != preseal.catalog.declarations
        ):
            return "denied"
        selected = resolve_domain_record_authority(
            app_home=preseal.app_home,
            activated=current_catalog.records[0],
            storage_session=storage_session,
        )
        if (
            not selected.is_external
            or selected.mode.id != preseal.catalog.scope_inputs.mode_id
            or selected.settings_revision != scope.payload["settings_revision"]
        ):
            return "denied"
        resolved_type = resolve_activated_connection_type_in_session(
            preseal.app_home,
            preseal.plugin_source_roots,
            preseal.connection_type.connection_type_id,
            storage_session=storage_session,
        )
        default = resolve_global_default_connection_in_session(
            home=preseal.app_home,
            plugin_source_roots=preseal.plugin_source_roots,
            connection_type_id=preseal.connection_type.connection_type_id,
            storage_session=storage_session,
        )
        if not default.available or default.connection is None:
            return "denied"
        current_connection = _bound_connection(default.connection, storage_session=storage_session)
        if resolved_type != preseal.connection_type or current_connection != preseal.connection:
            return "denied"
    except Exception:
        return "unavailable"
    return _exact_grant_state(
        app_home=preseal.app_home, preseal=preseal, scope=scope, storage_session=storage_session
    )


def _current_scoped_grant(session, *, preseal, scope):
    return session.scoped_permissions.get_current_with_event_revision(
        caller_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
        capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
    )


def _bind_invocation_grant(preseal, *, scope):
    if preseal.record_storage is None:
        return preseal
    with preseal.record_storage.snapshot() as session:
        _, revision = _current_scoped_grant(session, preseal=preseal, scope=scope)
        return replace(preseal, grant_revision=revision)


def _exact_grant_state(
    *,
    app_home: Path,
    preseal: _ExternalDomainRecordRoutePreseal,
    scope: DomainRecordExternalAuthorityScope,
    storage_session=None,
) -> Literal["ready", "denied", "unavailable"]:
    try:
        expected = ScopedPermissionGrant(
            caller_plugin_id=preseal.catalog.scope_inputs.declaring_plugin_id,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        record, revision = _current_scoped_grant(storage_session, preseal=preseal, scope=scope)
        if revision != preseal.grant_revision:
            return "denied"
        records = (record,)
    except Exception:
        return "unavailable"
    if type(records) is not tuple or len(records) != 1:
        return "unavailable"
    record = records[0]
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return "denied"
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != expected.caller_plugin_id
        or record.capability_name != expected.capability_name
        or record.risk_class is not DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS
        or record.authority_scope_schema_id != expected.authority_scope_schema_id
        or record.authority_scope_digest != expected.authority_scope_digest
        or record.authority_scope != scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return "unavailable"
    return "ready"
