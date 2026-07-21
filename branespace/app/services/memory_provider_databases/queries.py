from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.memory_operations.plans import (
    _MemoryProviderRuntimeCurrentness,
    _revalidate_memory_provider_runtime_currentness_for_host,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.plugins.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.plugins.migrations import load_plugin_migrations
from branespace.kernel.domain.capability_contracts import (
    CapabilityContractPackage,
    CapabilityContractReference,
    capability_contract_digest,
    capability_contract_package_manifest_value,
    capability_contract_reference_manifest_value,
    parse_capability_contract_packages,
    parse_capability_contract_references,
)
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinReadPurpose,
    seal_memory_active_generation_pin_database_binding,
    seal_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMigration,
    memory_provider_database_mode_for_contract,
    seal_memory_provider_database_binding,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)

MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON = "memory provider database facet unavailable."

_MemoryActiveGenerationPinDatabaseBinding = (
    MemoryActiveGenerationPinDatabaseBinding
    | MemoryRevectorizationActiveGenerationPinDatabaseBinding
)


class MemoryProviderDatabaseFacetUnavailable(RuntimeError):
    """Fixed host-facing failure for exact Memory database-facet resolution."""


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentMemoryProviderDatabaseEvidence:
    """Current provider, contract, artifact, activation, and migration identity."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    plugin_version: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    activation_event_id: str
    migrations: tuple[MemoryProviderDatabaseMigration, ...]

    def __repr__(self) -> str:
        return "<current memory provider database evidence>"


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryProviderDatabase:
    """Internal host composition inputs for one exact Memory database facet."""

    binding: MemoryProviderDatabaseBinding
    _app_home: Path = field(repr=False)
    _plugin_source_roots: tuple[Path, ...] = field(repr=False)
    _mounted_runtime: Any = field(repr=False)

    def __repr__(self) -> str:
        return "<prepared memory provider database>"


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryProfileProviderDatabase:
    """Exact provider-currentness custody for one Memory-profile database facet."""

    binding: MemoryProviderDatabaseBinding
    _app_home: Path = field(repr=False)
    _plugin_source_roots: tuple[Path, ...] = field(repr=False)
    _mounted_runtime: Any = field(repr=False)
    _provider_currentness: _MemoryProviderRuntimeCurrentness = field(repr=False)
    _operation_binding_digest: str = field(repr=False)

    def __repr__(self) -> str:
        return "<prepared Memory profile provider database>"


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryActiveGenerationPinDatabase:
    """Internal custody inputs for one exact preflight-purpose database read."""

    binding: _MemoryActiveGenerationPinDatabaseBinding
    _app_home: Path = field(repr=False)
    _plugin_source_roots: tuple[Path, ...] = field(repr=False)
    _mounted_runtime: Any = field(repr=False)

    def __repr__(self) -> str:
        return "<prepared Memory active-generation pin database>"


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryProfileActiveGenerationPinDatabase:
    binding: MemoryActiveGenerationPinDatabaseBinding
    _app_home: Path = field(repr=False)
    _plugin_source_roots: tuple[Path, ...] = field(repr=False)
    _mounted_runtime: Any = field(repr=False)
    _provider_currentness: _MemoryProviderRuntimeCurrentness = field(repr=False)


def _prepare_memory_provider_database(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    capability_name: str,
    operation_binding_digest: str,
) -> _PreparedMemoryProviderDatabase:
    """Resolve and seal one exact active Memory provider database binding."""

    prepared: _PreparedMemoryProviderDatabase | None = None
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        if not mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=source_roots,
        ):
            raise ValueError
        binding = _resolve_current_memory_provider_database_binding(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            capability_name=capability_name,
            operation_binding_digest=operation_binding_digest,
        )
        prepared = _PreparedMemoryProviderDatabase(
            binding=binding,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
        )
    except Exception:
        pass
    if prepared is None:
        raise _facet_unavailable() from None
    return prepared


def _revalidate_prepared_memory_provider_database(
    prepared: _PreparedMemoryProviderDatabase,
) -> None:
    """Re-resolve every mutable identity and require the exact sealed binding."""

    try:
        if type(prepared) is not _PreparedMemoryProviderDatabase:
            raise ValueError
        if type(prepared._mounted_runtime) is not MountedPluginRuntime or not (
            prepared._mounted_runtime._matches_host_identity(
                app_home=prepared._app_home,
                source_roots=prepared._plugin_source_roots,
            )
        ):
            raise ValueError
        current = _resolve_current_memory_provider_database_binding(
            app_home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            mounted_runtime=prepared._mounted_runtime,
            provider_id=prepared.binding.provider_id,
            capability_name=prepared.binding.capability_name,
            operation_binding_digest=prepared.binding.operation_binding_digest,
        )
        if current != prepared.binding:
            raise ValueError
    except Exception:
        valid = False
    else:
        valid = True
    if not valid:
        raise _facet_unavailable() from None


def _prepare_memory_profile_provider_database(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    operation_binding_digest: str,
) -> _PreparedMemoryProfileProviderDatabase:
    """Seal one Task-7 database binding from an exact Memory-profile route."""

    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        evidence = _resolve_current_memory_profile_provider_database_evidence(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=provider_currentness,
        )
        binding = seal_memory_provider_database_binding(
            provider_id=evidence.provider_id,
            provider_plugin_id=evidence.provider_plugin_id,
            capability_name=evidence.capability_name,
            contract_steward_plugin_id=evidence.contract_steward_plugin_id,
            contract_id=evidence.contract_id,
            contract_digest=evidence.contract_digest,
            plugin_version=evidence.plugin_version,
            activated_manifest_digest=evidence.activated_manifest_digest,
            runtime_artifact_revision=evidence.runtime_artifact_revision,
            activation_event_id=evidence.activation_event_id,
            operation_binding_digest=operation_binding_digest,
            migrations=evidence.migrations,
        )
        return _PreparedMemoryProfileProviderDatabase(
            binding=binding,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
            _provider_currentness=provider_currentness,
            _operation_binding_digest=binding.operation_binding_digest,
        )
    except Exception:
        raise _facet_unavailable() from None


def _revalidate_prepared_memory_profile_provider_database(
    prepared: _PreparedMemoryProfileProviderDatabase,
) -> None:
    """Re-seal the exact profile-owned database binding from current evidence."""

    try:
        if (
            type(prepared) is not _PreparedMemoryProfileProviderDatabase
            or type(prepared.binding) is not MemoryProviderDatabaseBinding
            or prepared.binding.operation_binding_digest != prepared._operation_binding_digest
        ):
            raise ValueError
        evidence = _resolve_current_memory_profile_provider_database_evidence(
            app_home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            mounted_runtime=prepared._mounted_runtime,
            provider_currentness=prepared._provider_currentness,
        )
        current = seal_memory_provider_database_binding(
            provider_id=evidence.provider_id,
            provider_plugin_id=evidence.provider_plugin_id,
            capability_name=evidence.capability_name,
            contract_steward_plugin_id=evidence.contract_steward_plugin_id,
            contract_id=evidence.contract_id,
            contract_digest=evidence.contract_digest,
            plugin_version=evidence.plugin_version,
            activated_manifest_digest=evidence.activated_manifest_digest,
            runtime_artifact_revision=evidence.runtime_artifact_revision,
            activation_event_id=evidence.activation_event_id,
            operation_binding_digest=prepared._operation_binding_digest,
            migrations=evidence.migrations,
        )
        if current != prepared.binding:
            raise ValueError
    except Exception:
        raise _facet_unavailable() from None


def _prepare_memory_active_generation_pin_database(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_id: str,
    capability_name: str,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    operation_nonce: str,
) -> _PreparedMemoryActiveGenerationPinDatabase:
    """Resolve and seal one exact Memory preflight-purpose database binding."""

    prepared: _PreparedMemoryActiveGenerationPinDatabase | None = None
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        if not mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=source_roots,
        ):
            raise ValueError
        evidence = _resolve_current_memory_provider_database_evidence(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            capability_name=capability_name,
        )
        binding = _seal_memory_active_generation_pin_database_binding_from_current_evidence(
            evidence=evidence,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            participant_ordinal=participant_ordinal,
            participant_required=participant_required,
            memory_scope_digest=memory_scope_digest,
            recipient_digest=recipient_digest,
            downstream_flow_digest=downstream_flow_digest,
            policy_digest=policy_digest,
            limits_digest=limits_digest,
            operation_nonce=operation_nonce,
        )
        prepared = _PreparedMemoryActiveGenerationPinDatabase(
            binding=binding,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
        )
    except Exception:
        pass
    if prepared is None:
        raise _facet_unavailable() from None
    return prepared


def _prepare_memory_profile_active_generation_pin_database(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    operation_nonce: str,
) -> _PreparedMemoryProfileActiveGenerationPinDatabase:
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        evidence = _resolve_current_memory_profile_provider_database_evidence(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=provider_currentness,
        )
        binding = _seal_memory_active_generation_pin_database_binding_from_current_evidence(
            evidence=evidence,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            participant_ordinal=participant_ordinal,
            participant_required=participant_required,
            memory_scope_digest=memory_scope_digest,
            recipient_digest=recipient_digest,
            downstream_flow_digest=downstream_flow_digest,
            policy_digest=policy_digest,
            limits_digest=limits_digest,
            operation_nonce=operation_nonce,
        )
        return _PreparedMemoryProfileActiveGenerationPinDatabase(
            binding=binding,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
            _provider_currentness=provider_currentness,
        )
    except Exception:
        raise _facet_unavailable() from None


def _revalidate_prepared_memory_profile_active_generation_pin_database(
    prepared: _PreparedMemoryProfileActiveGenerationPinDatabase,
) -> None:
    try:
        if type(prepared) is not _PreparedMemoryProfileActiveGenerationPinDatabase:
            raise ValueError
        binding = prepared.binding
        if type(binding) is not MemoryActiveGenerationPinDatabaseBinding:
            raise ValueError
        evidence = _resolve_current_memory_profile_provider_database_evidence(
            app_home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            mounted_runtime=prepared._mounted_runtime,
            provider_currentness=prepared._provider_currentness,
        )
        current = _seal_memory_active_generation_pin_database_binding_from_current_evidence(
            evidence=evidence,
            caller_plugin_id=binding.caller_plugin_id,
            caller_activated_manifest_digest=binding.caller_activated_manifest_digest,
            participant_ordinal=binding.participant_ordinal,
            participant_required=binding.participant_required,
            memory_scope_digest=binding.memory_scope_digest,
            recipient_digest=binding.recipient_digest,
            downstream_flow_digest=binding.downstream_flow_digest,
            policy_digest=binding.policy_digest,
            limits_digest=binding.limits_digest,
            operation_nonce=binding.operation_nonce,
        )
        if current != binding:
            raise ValueError
    except Exception:
        raise _facet_unavailable() from None


def _prepare_memory_revectorization_active_generation_pin_database(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    memory_scope_digest: str,
    operation_nonce: str,
    read_purpose: MemoryRevectorizationActiveGenerationPinReadPurpose,
) -> _PreparedMemoryActiveGenerationPinDatabase:
    """Resolve and seal one exact revectorization active-generation DB read."""

    prepared: _PreparedMemoryActiveGenerationPinDatabase | None = None
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        if not mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=source_roots,
        ):
            raise ValueError
        evidence = _resolve_current_memory_provider_database_evidence(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        )
        binding = _seal_memory_revectorization_active_generation_pin_database_binding_from_current_evidence(
            evidence=evidence,
            memory_scope_digest=memory_scope_digest,
            operation_nonce=operation_nonce,
            read_purpose=read_purpose,
        )
        prepared = _PreparedMemoryActiveGenerationPinDatabase(
            binding=binding,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
        )
    except Exception:
        pass
    if prepared is None:
        raise _facet_unavailable() from None
    return prepared


def _revalidate_prepared_memory_active_generation_pin_database(
    prepared: _PreparedMemoryActiveGenerationPinDatabase,
) -> None:
    """Re-resolve mutable provider DB evidence and require the exact pin seal."""

    try:
        if type(prepared) is not _PreparedMemoryActiveGenerationPinDatabase:
            raise ValueError
        if type(prepared._mounted_runtime) is not MountedPluginRuntime or not (
            prepared._mounted_runtime._matches_host_identity(
                app_home=prepared._app_home,
                source_roots=prepared._plugin_source_roots,
            )
        ):
            raise ValueError
        binding = prepared.binding
        evidence = _resolve_current_memory_provider_database_evidence(
            app_home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            mounted_runtime=prepared._mounted_runtime,
            provider_id=binding.provider_id,
            capability_name=binding.capability_name,
        )
        if type(binding) is MemoryActiveGenerationPinDatabaseBinding:
            current: _MemoryActiveGenerationPinDatabaseBinding = (
                _seal_memory_active_generation_pin_database_binding_from_current_evidence(
                    evidence=evidence,
                    caller_plugin_id=binding.caller_plugin_id,
                    caller_activated_manifest_digest=(binding.caller_activated_manifest_digest),
                    participant_ordinal=binding.participant_ordinal,
                    participant_required=binding.participant_required,
                    memory_scope_digest=binding.memory_scope_digest,
                    recipient_digest=binding.recipient_digest,
                    downstream_flow_digest=binding.downstream_flow_digest,
                    policy_digest=binding.policy_digest,
                    limits_digest=binding.limits_digest,
                    operation_nonce=binding.operation_nonce,
                )
            )
        elif type(binding) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
            current = _seal_memory_revectorization_active_generation_pin_database_binding_from_current_evidence(
                evidence=evidence,
                memory_scope_digest=binding.memory_scope_digest,
                operation_nonce=binding.operation_nonce,
                read_purpose=binding.read_purpose,
            )
        else:
            raise ValueError
        if current != binding:
            raise ValueError
    except Exception:
        valid = False
    else:
        valid = True
    if not valid:
        raise _facet_unavailable() from None


def _resolve_current_memory_provider_database_binding(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    capability_name: str,
    operation_binding_digest: str,
) -> MemoryProviderDatabaseBinding:
    evidence = _resolve_current_memory_provider_database_evidence(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        provider_id=provider_id,
        capability_name=capability_name,
    )
    return seal_memory_provider_database_binding(
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        capability_name=evidence.capability_name,
        contract_steward_plugin_id=evidence.contract_steward_plugin_id,
        contract_id=evidence.contract_id,
        contract_digest=evidence.contract_digest,
        plugin_version=evidence.plugin_version,
        activated_manifest_digest=evidence.activated_manifest_digest,
        runtime_artifact_revision=evidence.runtime_artifact_revision,
        activation_event_id=evidence.activation_event_id,
        operation_binding_digest=operation_binding_digest,
        migrations=evidence.migrations,
    )


def _resolve_current_memory_provider_database_evidence(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    capability_name: str,
) -> _CurrentMemoryProviderDatabaseEvidence:
    """Resolve the one shared current identity used by both database seals."""

    if type(mounted_runtime) is not MountedPluginRuntime or not (
        mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=plugin_source_roots,
        )
    ):
        raise ValueError
    runtime = mounted_runtime.loading_result
    if (
        type(runtime.active_capabilities) is not ActiveCapabilityRegistry
        or not runtime.active_capabilities.sealed
    ):
        raise ValueError
    provider_matches = tuple(
        descriptor
        for descriptor in runtime.active_capabilities.descriptors_for(capability_name)
        if descriptor.provider_id == provider_id
    )
    if len(provider_matches) != 1:
        raise ValueError
    provider = provider_matches[0]
    if (
        type(provider) is not ActiveCapabilityProviderDescriptor
        or provider.risk_class is not RiskClass.HIGH
        or provider.capability_name != capability_name
    ):
        raise ValueError

    handler_matches = tuple(
        handler
        for handler in runtime.provider_handlers
        if (
            handler.provider_id,
            handler.provider_plugin_id,
            handler.capability_name,
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
    )
    if len(handler_matches) != 1:
        raise ValueError
    handler = handler_matches[0]
    if type(handler) is not ProviderHandlerReference or not handler.accepts_context:
        raise ValueError
    if (
        ProviderHandlerReference(
            provider_id=handler.provider_id,
            provider_plugin_id=handler.provider_plugin_id,
            capability_name=handler.capability_name,
            handler=handler.handler,
        )
        != handler
    ):
        raise ValueError

    sidecar_matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if (
            sidecar.provider_id,
            sidecar.provider_plugin_id,
            sidecar.capability_name,
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
    )
    if len(sidecar_matches) != 1:
        raise ValueError
    sidecar = sidecar_matches[0]
    if type(sidecar) is not ProviderContractSidecarResult:
        raise ValueError
    if (
        ProviderContractSidecarResult(
            provider_id=sidecar.provider_id,
            provider_plugin_id=sidecar.provider_plugin_id,
            capability_name=sidecar.capability_name,
            activated_manifest_digest=sidecar.activated_manifest_digest,
            runtime_artifact_revision=sidecar.runtime_artifact_revision,
            steward_plugin_id=sidecar.steward_plugin_id,
            contract_id=sidecar.contract_id,
            contract_digest=sidecar.contract_digest,
        )
        != sidecar
    ):
        raise ValueError
    memory_provider_database_mode_for_contract(
        capability_name=sidecar.capability_name,
        contract_steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
    )

    selected_load_results = tuple(
        result
        for result in runtime.plugin_results
        if result.plugin_id == provider.provider_plugin_id
    )
    if len(selected_load_results) != 1:
        raise ValueError
    selected_load_result = selected_load_results[0]
    if (
        type(selected_load_result) is not PluginRuntimeLoadResult
        or selected_load_result.state is not PluginRuntimeLoadState.LOADED
        or selected_load_result.provider_ids.count(provider.provider_id) != 1
        or selected_load_result.provider_handler_ids.count(provider.provider_id) != 1
        or selected_load_result.provider_contract_sidecars.count(sidecar) != 1
    ):
        raise ValueError

    runtime_identity_matches = tuple(
        identity
        for identity in runtime.activated_manifest_digests
        if identity.plugin_id == provider.provider_plugin_id
    )
    if len(runtime_identity_matches) != 1:
        raise ValueError
    runtime_identity = runtime_identity_matches[0]
    if (
        type(runtime_identity) is not ActivatedPluginManifestDigest
        or runtime_identity.runtime_artifact_revision is None
        or ActivatedPluginManifestDigest(
            plugin_id=runtime_identity.plugin_id,
            manifest_digest=runtime_identity.manifest_digest,
            runtime_artifact_revision=runtime_identity.runtime_artifact_revision,
        )
        != runtime_identity
    ):
        raise ValueError

    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        raise ValueError
    lifecycle_matches = tuple(
        record for record in lifecycle_records if record.plugin_id == provider.provider_plugin_id
    )
    if len(lifecycle_matches) != 1:
        raise ValueError

    discovery = discover_source_plugins(plugin_source_roots)
    activation_candidates = discover_activation_manifest_candidates(discovery)
    current_activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=activation_statuses,
    )
    activated_matches = tuple(
        activated
        for activated in current_activated
        if activated.plugin_id == provider.provider_plugin_id
    )
    if len(activated_matches) != 1:
        raise ValueError
    activated = activated_matches[0]
    status = activation_statuses.get(provider.provider_plugin_id)
    if status is None or not status.activated:
        raise ValueError

    exact_manifest_identity = (
        activated.plugin_id,
        activated.version,
        activated.manifest_path,
        activated.manifest_digest,
        activated.runtime_artifact_revision,
    )
    if exact_manifest_identity != (
        status.plugin_id,
        status.version,
        status.manifest_path,
        status.manifest_digest,
        status.runtime_artifact_revision,
    ):
        raise ValueError
    if (
        activated.manifest_digest != runtime_identity.manifest_digest
        or activated.runtime_artifact_revision != runtime_identity.runtime_artifact_revision
        or sidecar.activated_manifest_digest != activated.manifest_digest
        or sidecar.runtime_artifact_revision != activated.runtime_artifact_revision
    ):
        raise ValueError

    steward_matches = tuple(
        current for current in current_activated if current.plugin_id == sidecar.steward_plugin_id
    )
    steward_lifecycle_matches = tuple(
        record for record in lifecycle_records if record.plugin_id == sidecar.steward_plugin_id
    )
    if len(steward_matches) != 1 or len(steward_lifecycle_matches) != 1:
        raise ValueError
    steward = steward_matches[0]
    steward_status = activation_statuses.get(sidecar.steward_plugin_id)
    if steward_status is None or not steward_status.activated:
        raise ValueError
    if (
        steward.plugin_id,
        steward.version,
        steward.manifest_path,
        steward.manifest_digest,
        steward.runtime_artifact_revision,
    ) != (
        steward_status.plugin_id,
        steward_status.version,
        steward_status.manifest_path,
        steward_status.manifest_digest,
        steward_status.runtime_artifact_revision,
    ):
        raise ValueError
    _require_current_memory_contract_package_and_reference(
        provider_manifest=activated.manifest,
        steward_manifest=steward.manifest,
        provider_capability_name=provider.capability_name,
        steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
    )

    runtime_artifact_revision = activated.runtime_artifact_revision
    if runtime_artifact_revision is None or not activated.manifest.runtime_artifacts:
        raise ValueError
    staged = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=activated.plugin_id,
        runtime_artifact_revision=runtime_artifact_revision,
    )
    if tuple(artifact.path for artifact in staged.artifacts) != (
        activated.manifest.runtime_artifacts
    ):
        raise ValueError

    migrations = load_plugin_migrations(
        plugin_root=Path(activated.manifest_path).parent,
        migration_paths=activated.manifest.migrations,
    )
    return _CurrentMemoryProviderDatabaseEvidence(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        contract_steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
        plugin_version=activated.version,
        activated_manifest_digest=activated.manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        activation_event_id=status.event_id,
        migrations=tuple(
            MemoryProviderDatabaseMigration(
                migration_path=migration.migration_path,
                checksum=migration.checksum,
            )
            for migration in migrations
        ),
    )


def _resolve_current_memory_profile_provider_database_evidence(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
) -> _CurrentMemoryProviderDatabaseEvidence:
    if type(mounted_runtime) is not MountedPluginRuntime or not (
        mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=plugin_source_roots,
        )
    ):
        raise ValueError
    identity = _revalidate_memory_provider_runtime_currentness_for_host(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=mounted_runtime.loading_result,
        currentness=provider_currentness,
    )
    memory_provider_database_mode_for_contract(
        capability_name=identity.capability_name,
        contract_steward_plugin_id=identity.contract_steward_plugin_id,
        contract_id=identity.contract_id,
        contract_digest=identity.contract_digest,
    )

    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        raise ValueError
    if (
        sum(record.plugin_id == identity.provider_owner_plugin_id for record in lifecycle_records)
        != 1
    ):
        raise ValueError

    discovery = discover_source_plugins(plugin_source_roots)
    activation_candidates = discover_activation_manifest_candidates(discovery)
    current_activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=activation_statuses,
    )
    activated_matches = tuple(
        activated
        for activated in current_activated
        if activated.plugin_id == identity.provider_owner_plugin_id
    )
    if len(activated_matches) != 1:
        raise ValueError
    activated = activated_matches[0]
    status = activation_statuses.get(identity.provider_owner_plugin_id)
    if (
        status is None
        or not status.activated
        or status.plugin_id != identity.provider_owner_plugin_id
    ):
        raise ValueError
    if (
        activated.plugin_id,
        activated.version,
        activated.manifest_path,
        activated.manifest_digest,
        activated.runtime_artifact_revision,
    ) != (
        status.plugin_id,
        status.version,
        status.manifest_path,
        status.manifest_digest,
        status.runtime_artifact_revision,
    ):
        raise ValueError
    if (
        activated.manifest_digest != identity.activated_manifest_digest
        or activated.runtime_artifact_revision != identity.runtime_artifact_revision
        or status.runtime_artifact_revision != identity.runtime_artifact_revision
    ):
        raise ValueError

    steward_matches = tuple(
        current
        for current in current_activated
        if current.plugin_id == identity.contract_steward_plugin_id
    )
    steward_lifecycle_matches = tuple(
        record
        for record in lifecycle_records
        if record.plugin_id == identity.contract_steward_plugin_id
    )
    if len(steward_matches) != 1 or len(steward_lifecycle_matches) != 1:
        raise ValueError
    steward = steward_matches[0]
    steward_status = activation_statuses.get(identity.contract_steward_plugin_id)
    if steward_status is None or not steward_status.activated:
        raise ValueError
    if (
        steward.plugin_id,
        steward.version,
        steward.manifest_path,
        steward.manifest_digest,
        steward.runtime_artifact_revision,
    ) != (
        steward_status.plugin_id,
        steward_status.version,
        steward_status.manifest_path,
        steward_status.manifest_digest,
        steward_status.runtime_artifact_revision,
    ):
        raise ValueError
    _require_current_memory_contract_package_and_reference(
        provider_manifest=activated.manifest,
        steward_manifest=steward.manifest,
        provider_capability_name=identity.capability_name,
        steward_plugin_id=identity.contract_steward_plugin_id,
        contract_id=identity.contract_id,
        contract_digest=identity.contract_digest,
    )

    runtime_artifact_revision = activated.runtime_artifact_revision
    if runtime_artifact_revision is None or not activated.manifest.runtime_artifacts:
        raise ValueError
    staged = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=activated.plugin_id,
        runtime_artifact_revision=runtime_artifact_revision,
    )
    if tuple(artifact.path for artifact in staged.artifacts) != (
        activated.manifest.runtime_artifacts
    ):
        raise ValueError

    migrations = load_plugin_migrations(
        plugin_root=Path(activated.manifest_path).parent,
        migration_paths=activated.manifest.migrations,
    )
    return _CurrentMemoryProviderDatabaseEvidence(
        provider_id=identity.provider_id,
        provider_plugin_id=identity.provider_owner_plugin_id,
        capability_name=identity.capability_name,
        contract_steward_plugin_id=identity.contract_steward_plugin_id,
        contract_id=identity.contract_id,
        contract_digest=identity.contract_digest,
        plugin_version=activated.version,
        activated_manifest_digest=activated.manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        activation_event_id=status.event_id,
        migrations=tuple(
            MemoryProviderDatabaseMigration(migration.migration_path, migration.checksum)
            for migration in migrations
        ),
    )


def _seal_memory_active_generation_pin_database_binding_from_current_evidence(
    *,
    evidence: _CurrentMemoryProviderDatabaseEvidence,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    operation_nonce: str,
) -> MemoryActiveGenerationPinDatabaseBinding:
    """Seal one preflight-purpose binding from current provider DB evidence."""

    if type(evidence) is not _CurrentMemoryProviderDatabaseEvidence:
        raise ValueError
    return seal_memory_active_generation_pin_database_binding(
        caller_plugin_id=caller_plugin_id,
        caller_activated_manifest_digest=caller_activated_manifest_digest,
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        capability_name=evidence.capability_name,
        contract_steward_plugin_id=evidence.contract_steward_plugin_id,
        contract_id=evidence.contract_id,
        contract_digest=evidence.contract_digest,
        plugin_version=evidence.plugin_version,
        provider_activated_manifest_digest=evidence.activated_manifest_digest,
        provider_runtime_artifact_revision=evidence.runtime_artifact_revision,
        activation_event_id=evidence.activation_event_id,
        participant_ordinal=participant_ordinal,
        participant_required=participant_required,
        memory_scope_digest=memory_scope_digest,
        recipient_digest=recipient_digest,
        downstream_flow_digest=downstream_flow_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        operation_nonce=operation_nonce,
        migrations=evidence.migrations,
    )


def _seal_memory_revectorization_active_generation_pin_database_binding_from_current_evidence(
    *,
    evidence: _CurrentMemoryProviderDatabaseEvidence,
    memory_scope_digest: str,
    operation_nonce: str,
    read_purpose: MemoryRevectorizationActiveGenerationPinReadPurpose,
) -> MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    """Seal one revectorization pin-read binding from current DB evidence."""

    if (
        type(evidence) is not _CurrentMemoryProviderDatabaseEvidence
        or evidence.capability_name != MEMORY_REVECTORIZE_CAPABILITY_NAME
    ):
        raise ValueError
    return seal_memory_revectorization_active_generation_pin_database_binding(
        provider_id=evidence.provider_id,
        provider_plugin_id=evidence.provider_plugin_id,
        capability_name=evidence.capability_name,
        contract_steward_plugin_id=evidence.contract_steward_plugin_id,
        contract_id=evidence.contract_id,
        contract_digest=evidence.contract_digest,
        plugin_version=evidence.plugin_version,
        provider_activated_manifest_digest=evidence.activated_manifest_digest,
        provider_runtime_artifact_revision=evidence.runtime_artifact_revision,
        activation_event_id=evidence.activation_event_id,
        memory_scope_digest=memory_scope_digest,
        operation_nonce=operation_nonce,
        read_purpose=read_purpose,
        migrations=evidence.migrations,
    )


def _require_current_memory_contract_package_and_reference(
    *,
    provider_manifest: Any,
    steward_manifest: Any,
    provider_capability_name: str,
    steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> None:
    package_matches = tuple(
        package
        for package in steward_manifest.capabilities.contracts
        if package.contract_id == contract_id
        and package.capability_name == provider_capability_name
    )
    if len(package_matches) != 1:
        raise ValueError
    package = package_matches[0]
    if type(package) is not CapabilityContractPackage:
        raise ValueError
    reconstructed_packages = parse_capability_contract_packages(
        (capability_contract_package_manifest_value(package),)
    )
    if reconstructed_packages != (package,):
        raise ValueError
    current_contract_digest = capability_contract_digest(
        steward_plugin_id=steward_plugin_id,
        package=reconstructed_packages[0],
    )
    if current_contract_digest != contract_digest:
        raise ValueError

    provided_matches = tuple(
        provided
        for provided in provider_manifest.capabilities.provides
        if provided.name == provider_capability_name
    )
    if len(provided_matches) != 1 or provided_matches[0].risk_class is not RiskClass.HIGH:
        raise ValueError
    reference_matches = tuple(
        reference
        for reference in provided_matches[0].contract_references
        if reference.steward_plugin_id == steward_plugin_id and reference.contract_id == contract_id
    )
    if len(reference_matches) != 1:
        raise ValueError
    reference = reference_matches[0]
    if type(reference) is not CapabilityContractReference:
        raise ValueError
    reconstructed_references = parse_capability_contract_references(
        (capability_contract_reference_manifest_value(reference),),
        field_name="Memory provider contract reference",
    )
    if (
        reconstructed_references != (reference,)
        or reference.contract_digest != current_contract_digest
    ):
        raise ValueError


def _facet_unavailable() -> MemoryProviderDatabaseFacetUnavailable:
    return MemoryProviderDatabaseFacetUnavailable(MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON)
