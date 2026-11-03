from __future__ import annotations

from collections.abc import Iterable
from dataclasses import (
    dataclass,
    field,
)
from inspect import getattr_static
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    _observe_contract_identity,
    _plan_unavailable,
    _recall_contract_identity,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)


@dataclass(frozen=True, slots=True, repr=False)
class _MemorySourceEvidence:
    app_home: Path
    records: tuple[SourcePluginRecord, ...]
    catalog: DeclaredCapabilityContractCatalog


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryProviderRuntimeEvidence:
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryProviderRuntimeIdentity:
    provider_id: str
    provider_owner_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    activated_manifest_digest: str
    runtime_artifact_revision: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRuntimeEvidence:
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)


def _resolve_memory_runtime_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    selection: MemoryObserveParticipantSelection | MemoryRecallParticipantSelection,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest | None,
) -> _MemoryRuntimeEvidence:
    evidence = _resolve_memory_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        source=source,
        caller_activation=caller_activation,
    )
    if selection.dependency.owner_activation != evidence.provider_activation:
        raise _plan_unavailable()
    return evidence


def _resolve_memory_prebinding_runtime_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    provider_id: str,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest | None,
) -> _MemoryRuntimeEvidence:
    current_caller = _validate_caller(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        contract_identity=contract_identity,
        source=source,
    )
    if caller_activation is not None and current_caller != caller_activation:
        raise _plan_unavailable()
    provider_evidence = _resolve_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=provider_id,
        source=source,
    )
    return _compose_memory_runtime_evidence(
        caller_activation=current_caller,
        provider_evidence=provider_evidence,
    )


def _resolve_memory_provider_prebinding_runtime_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    provider_id: str,
    source: _MemorySourceEvidence,
) -> _MemoryProviderRuntimeEvidence:
    provider = _exact_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=capability_name,
        provider_id=provider_id,
    )
    handler = _exact_handler(runtime_snapshot=runtime_snapshot, provider=provider)
    if not handler.accepts_context:
        raise _plan_unavailable()
    provider_activation = _exact_activation(
        runtime_snapshot,
        plugin_id=provider.provider_plugin_id,
    )
    if provider_activation.runtime_artifact_revision is None:
        raise _plan_unavailable()
    sidecar = _exact_sidecar(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        provider_activation=provider_activation,
        contract_identity=contract_identity,
    )
    load_result = _exact_loaded_result(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        sidecar=sidecar,
    )
    _require_source_activation(
        source=source,
        activation=provider_activation,
    )
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=provider.provider_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        capability_name=capability_name,
        contract_identity=contract_identity,
    )
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    return _MemoryProviderRuntimeEvidence(
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=sidecar,
        provider_load_result=load_result,
        handler=handler,
    )


def _compose_memory_runtime_evidence(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    provider_evidence: _MemoryProviderRuntimeEvidence,
) -> _MemoryRuntimeEvidence:
    if type(caller_activation) is not ActivatedPluginManifestDigest:
        raise _plan_unavailable()
    exact_caller = ActivatedPluginManifestDigest(
        plugin_id=caller_activation.plugin_id,
        manifest_digest=caller_activation.manifest_digest,
        runtime_artifact_revision=caller_activation.runtime_artifact_revision,
    )
    if caller_activation != exact_caller:
        raise _plan_unavailable()
    _validate_memory_provider_runtime_evidence(provider_evidence)
    return _MemoryRuntimeEvidence(
        caller_activation=caller_activation,
        provider=provider_evidence.provider,
        provider_activation=provider_evidence.provider_activation,
        provider_contract=provider_evidence.provider_contract,
        provider_load_result=provider_evidence.provider_load_result,
        handler=provider_evidence.handler,
    )


def _revalidate_memory_provider_prebinding_runtime_evidence(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    evidence: _MemoryProviderRuntimeEvidence,
) -> _MemoryProviderRuntimeEvidence:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise _plan_unavailable()
    if type(source) is not _MemorySourceEvidence:
        raise _plan_unavailable()
    _validate_memory_provider_runtime_evidence(evidence)
    current = _resolve_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        capability_name=evidence.provider.capability_name,
        contract_identity=(
            evidence.provider_contract.steward_plugin_id,
            evidence.provider_contract.contract_id,
            evidence.provider_contract.contract_digest,
        ),
        provider_id=evidence.provider.provider_id,
        source=source,
    )
    if (
        current.provider != evidence.provider
        or current.provider_activation != evidence.provider_activation
        or current.provider_contract != evidence.provider_contract
        or current.provider_load_result != evidence.provider_load_result
        or current.handler.provider_id != evidence.handler.provider_id
        or current.handler.provider_plugin_id != evidence.handler.provider_plugin_id
        or current.handler.capability_name != evidence.handler.capability_name
        or current.handler.accepts_context is not evidence.handler.accepts_context
        or current.handler.handler is not evidence.handler.handler
    ):
        raise _plan_unavailable()
    return current


def _validate_memory_provider_runtime_evidence(
    evidence: _MemoryProviderRuntimeEvidence,
) -> None:
    if (
        type(evidence) is not _MemoryProviderRuntimeEvidence
        or type(evidence.provider) is not ActiveCapabilityProviderDescriptor
        or type(evidence.provider_activation) is not ActivatedPluginManifestDigest
        or type(evidence.provider_contract) is not ProviderContractSidecarResult
        or type(evidence.provider_load_result) is not PluginRuntimeLoadResult
        or type(evidence.handler) is not ProviderHandlerReference
        or evidence.provider.risk_class is not RiskClass.HIGH
        or evidence.provider_activation.plugin_id != evidence.provider.provider_plugin_id
        or evidence.provider_activation.runtime_artifact_revision is None
        or evidence.provider_contract.provider_id != evidence.provider.provider_id
        or evidence.provider_contract.provider_plugin_id != evidence.provider.provider_plugin_id
        or evidence.provider_contract.capability_name != evidence.provider.capability_name
        or evidence.provider_contract.activated_manifest_digest
        != evidence.provider_activation.manifest_digest
        or evidence.provider_contract.runtime_artifact_revision
        != evidence.provider_activation.runtime_artifact_revision
        or evidence.handler.provider_id != evidence.provider.provider_id
        or evidence.handler.provider_plugin_id != evidence.provider.provider_plugin_id
        or evidence.handler.capability_name != evidence.provider.capability_name
        or not evidence.handler.accepts_context
        or evidence.provider_load_result.state is not PluginRuntimeLoadState.LOADED
        or evidence.provider_load_result.plugin_id != evidence.provider.provider_plugin_id
        or evidence.provider_load_result.provider_ids.count(evidence.provider.provider_id) != 1
        or evidence.provider_load_result.provider_handler_ids.count(evidence.provider.provider_id)
        != 1
        or evidence.provider_load_result.provider_contract_sidecars.count(
            evidence.provider_contract
        )
        != 1
    ):
        raise _plan_unavailable()


def _revalidate_memory_prebinding_runtime_evidence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> _MemoryRuntimeEvidence:
    if (
        type(evidence) is not _MemoryRuntimeEvidence
        or type(evidence.caller_activation) is not ActivatedPluginManifestDigest
        or type(evidence.provider) is not ActiveCapabilityProviderDescriptor
        or type(evidence.provider_activation) is not ActivatedPluginManifestDigest
        or type(evidence.provider_contract) is not ProviderContractSidecarResult
        or type(evidence.provider_load_result) is not PluginRuntimeLoadResult
        or type(evidence.handler) is not ProviderHandlerReference
    ):
        raise _plan_unavailable()
    roots = _source_roots(plugin_source_roots)
    source = _source_evidence(home=home, source_roots=roots)
    current = _resolve_memory_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        capability_name=evidence.provider.capability_name,
        contract_identity=(
            evidence.provider_contract.steward_plugin_id,
            evidence.provider_contract.contract_id,
            evidence.provider_contract.contract_digest,
        ),
        provider_id=evidence.provider.provider_id,
        source=source,
        caller_activation=evidence.caller_activation,
    )
    if (
        current.caller_activation != evidence.caller_activation
        or current.provider != evidence.provider
        or current.provider_activation != evidence.provider_activation
        or current.provider_contract != evidence.provider_contract
        or current.provider_load_result != evidence.provider_load_result
        or current.handler.provider_id != evidence.handler.provider_id
        or current.handler.provider_plugin_id != evidence.handler.provider_plugin_id
        or current.handler.capability_name != evidence.handler.capability_name
        or current.handler.accepts_context is not evidence.handler.accepts_context
        or current.handler.handler is not evidence.handler.handler
    ):
        raise _plan_unavailable()
    return current


def _validate_caller(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    source: _MemorySourceEvidence,
) -> ActivatedPluginManifestDigest:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise _plan_unavailable()
    if (
        type(caller_plugin_id) is not str
        or not caller_plugin_id
        or caller_plugin_id.strip() != caller_plugin_id
    ):
        raise _plan_unavailable()
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
        )
        is not None
    ):
        raise _plan_unavailable()
    registry = runtime_snapshot.active_capabilities
    if (
        type(registry) is not ActiveCapabilityRegistry
        or not registry.sealed
        or not registry.has_plugin(caller_plugin_id)
        or not registry.plugin_requires(caller_plugin_id, capability_name)
    ):
        raise _plan_unavailable()
    activation = _exact_activation(runtime_snapshot, plugin_id=caller_plugin_id)
    _require_source_activation(source=source, activation=activation)
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=caller_plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
        capability_name=capability_name,
        contract_identity=contract_identity,
    )
    return activation


def _exact_provider(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    capability_name: str,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        descriptor
        for descriptor in runtime_snapshot.active_capabilities.descriptors_for(capability_name)
        if descriptor.provider_id == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise _plan_unavailable()
    provider = matches[0]
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=capability_name,
        risk_class=RiskClass.HIGH,
    )
    if provider != exact:
        raise _plan_unavailable()
    return exact


def _exact_handler(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ProviderHandlerReference:
    matches = tuple(
        candidate
        for candidate in runtime_snapshot.provider_handlers
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderHandlerReference:
        raise _plan_unavailable()
    handler = matches[0]
    exact = ProviderHandlerReference(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        handler=handler.handler,
        model_request_preparer=handler.model_request_preparer,
    )
    if handler != exact:
        raise _plan_unavailable()
    return exact


def _exact_activation(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        candidate
        for candidate in runtime_snapshot.activated_manifest_digests
        if getattr(candidate, "plugin_id", None) == plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActivatedPluginManifestDigest:
        raise _plan_unavailable()
    activation = matches[0]
    exact = ActivatedPluginManifestDigest(
        plugin_id=activation.plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    if activation != exact:
        raise _plan_unavailable()
    return exact


def _require_current_activation_identity(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    activation: ActivatedPluginManifestDigest,
) -> None:
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or type(activation) is not ActivatedPluginManifestDigest
    ):
        raise _plan_unavailable()
    matches = tuple(
        candidate
        for candidate in runtime_snapshot.activated_manifest_digests
        if getattr(candidate, "plugin_id", None) == activation.plugin_id
    )
    if len(matches) != 1 or matches[0] is not activation:
        raise _plan_unavailable()
    exact = ActivatedPluginManifestDigest(
        plugin_id=activation.plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    if activation != exact:
        raise _plan_unavailable()


def _exact_sidecar(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    provider_activation: ActivatedPluginManifestDigest,
    contract_identity: tuple[str, str, str],
) -> ProviderContractSidecarResult:
    steward_plugin_id, contract_id, contract_digest = contract_identity
    matches = tuple(
        candidate
        for candidate in runtime_snapshot.provider_contract_sidecars
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
            getattr(candidate, "steward_plugin_id", None),
            getattr(candidate, "contract_id", None),
            getattr(candidate, "contract_digest", None),
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
            steward_plugin_id,
            contract_id,
            contract_digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _plan_unavailable()
    sidecar = matches[0]
    exact = ProviderContractSidecarResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        activated_manifest_digest=provider_activation.manifest_digest,
        runtime_artifact_revision=provider_activation.runtime_artifact_revision or "",
        steward_plugin_id=steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    if sidecar != exact:
        raise _plan_unavailable()
    return exact


def _exact_loaded_result(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    sidecar: ProviderContractSidecarResult,
) -> PluginRuntimeLoadResult:
    matches = tuple(
        result
        for result in runtime_snapshot.plugin_results
        if getattr(result, "plugin_id", None) == provider.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not PluginRuntimeLoadResult:
        raise _plan_unavailable()
    result = matches[0]
    if (
        result.state is not PluginRuntimeLoadState.LOADED
        or type(result.provider_ids) is not tuple
        or type(result.provider_handler_ids) is not tuple
        or type(result.provider_contract_sidecars) is not tuple
        or result.provider_ids.count(provider.provider_id) != 1
        or result.provider_handler_ids.count(provider.provider_id) != 1
        or result.provider_contract_sidecars.count(sidecar) != 1
    ):
        raise _plan_unavailable()
    return result


def _exact_model_inference_authority(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    matches = tuple(
        candidate
        for candidate in runtime_snapshot.model_inference_authorities
        if (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
        )
        == (provider.provider_id, provider.provider_plugin_id)
    )
    if len(matches) != 1 or type(matches[0]) is not ModelInferenceProviderAuthorityDescriptor:
        raise _plan_unavailable()
    authority = matches[0]
    exact = ModelInferenceProviderAuthorityDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if authority != exact:
        raise _plan_unavailable()
    return exact


def _source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise _plan_unavailable()
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if any(not root.is_dir() for root in roots):
        raise _plan_unavailable()
    return roots


def _source_evidence(
    *,
    home: Path | None,
    source_roots: tuple[Path, ...],
    _source_discovery: SourcePluginDiscovery | None = None,
) -> _MemorySourceEvidence:
    if _source_discovery is None:
        discovery = discover_source_plugins(source_roots)
    else:
        if type(_source_discovery) is not SourcePluginDiscovery or any(
            type(values) is not tuple or any(type(value) is not expected for value in values)
            for values, expected in (
                (_source_discovery.records, SourcePluginRecord),
                (_source_discovery.errors, SourceManifestError),
                (_source_discovery.conflicts, SourceManifestConflict),
            )
        ):
            raise _plan_unavailable()
        discovery = _source_discovery
    if discovery.errors or discovery.conflicts:
        raise _plan_unavailable()
    catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
    if not catalog.structurally_valid():
        raise _plan_unavailable()
    return _MemorySourceEvidence(
        app_home=resolve_home(home),
        records=discovery.records,
        catalog=catalog,
    )


def _profile_memory_route_source_evidence(
    *,
    home: Path | None,
    source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    provider_id: str,
    retention_inference: MemoryRetentionInferenceDependency | None,
) -> _MemorySourceEvidence:
    expected_contract_identity = {
        MEMORY_OBSERVE_CAPABILITY_NAME: _observe_contract_identity(),
        MEMORY_RECALL_CAPABILITY_NAME: _recall_contract_identity(),
    }.get(capability_name)
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or type(contract_identity) is not tuple
        or contract_identity != expected_contract_identity
        or (
            retention_inference is not None
            and type(retention_inference) is not MemoryRetentionInferenceDependency
        )
        or (capability_name == MEMORY_RECALL_CAPABILITY_NAME and retention_inference is not None)
    ):
        raise _plan_unavailable()
    provider = _exact_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=capability_name,
        provider_id=provider_id,
    )
    selected_plugin_ids = [
        contract_identity[0],
        provider.provider_plugin_id,
    ]
    if retention_inference is not None:
        retention_provider = retention_inference.provider
        retention_activation = retention_inference.provider_activation
        retention_contract = retention_inference.provider_contract
        if (
            type(retention_provider) is not ActiveCapabilityProviderDescriptor
            or type(retention_activation) is not ActivatedPluginManifestDigest
            or type(retention_contract) is not ProviderContractSidecarResult
            or retention_provider.capability_name != MODEL_INFER_CAPABILITY_NAME
            or retention_activation.plugin_id != retention_provider.provider_plugin_id
            or retention_contract.provider_id != retention_provider.provider_id
            or retention_contract.provider_plugin_id != retention_provider.provider_plugin_id
            or retention_contract.capability_name != MODEL_INFER_CAPABILITY_NAME
            or retention_contract.activated_manifest_digest != retention_activation.manifest_digest
            or retention_contract.runtime_artifact_revision
            != retention_activation.runtime_artifact_revision
        ):
            raise _plan_unavailable()
        selected_plugin_ids.extend(
            (
                retention_contract.steward_plugin_id,
                retention_provider.provider_plugin_id,
            )
        )
    discovery = discover_source_plugins(source_roots)
    if discovery.errors or discovery.conflicts:
        raise _plan_unavailable()
    selected_records: list[SourcePluginRecord] = []
    for plugin_id in dict.fromkeys(selected_plugin_ids):
        matches = tuple(record for record in discovery.records if record.manifest.id == plugin_id)
        if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
            raise _plan_unavailable()
        selected_records.append(matches[0])
    records = tuple(selected_records)
    catalog = DeclaredCapabilityContractCatalog.from_source_records(records)
    return _MemorySourceEvidence(
        app_home=resolve_home(home),
        records=records,
        catalog=catalog,
    )


def _require_source_activation(
    *,
    source: _MemorySourceEvidence,
    activation: ActivatedPluginManifestDigest,
) -> SourcePluginRecord:
    matches = tuple(
        record for record in source.records if record.manifest.id == activation.plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not SourcePluginRecord:
        raise _plan_unavailable()
    record = matches[0]
    if manifest_contract_digest(record.manifest) != activation.manifest_digest:
        raise _plan_unavailable()
    artifact_revision = activation.runtime_artifact_revision
    artifact_paths = record.manifest.runtime_artifacts
    if artifact_revision is None:
        if artifact_paths:
            raise _plan_unavailable()
    else:
        if not artifact_paths:
            raise _plan_unavailable()
        staged = verify_plugin_runtime_artifact_stage(
            app_home=source.app_home,
            plugin_id=activation.plugin_id,
            runtime_artifact_revision=artifact_revision,
        )
        if tuple(artifact.path for artifact in staged.artifacts) != artifact_paths:
            raise _plan_unavailable()
    return record


def _require_exact_contract_package(
    *,
    source: _MemorySourceEvidence,
    contract_identity: tuple[str, str, str],
) -> DeclaredCapabilityContractPackage:
    steward_plugin_id, contract_id, contract_digest = contract_identity
    matches = tuple(
        package
        for package in source.catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.contract_digest,
        )
        == (steward_plugin_id, contract_id, contract_digest)
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractPackage:
        raise _plan_unavailable()
    return matches[0]


def _require_exact_contract_reference(
    *,
    source: _MemorySourceEvidence,
    declaring_plugin_id: str,
    direction: CapabilityContractReferenceDirection,
    capability_name: str,
    contract_identity: tuple[str, str, str],
) -> DeclaredCapabilityContractReference:
    steward_plugin_id, contract_id, contract_digest = contract_identity
    matches = tuple(
        reference
        for reference in source.catalog.references()
        if (
            reference.declaring_plugin_id,
            reference.direction,
            reference.capability_name,
            reference.declared_steward_plugin_id,
            reference.contract_id,
            reference.declared_contract_digest,
        )
        == (
            declaring_plugin_id,
            direction,
            capability_name,
            steward_plugin_id,
            contract_id,
            contract_digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractReference:
        raise _plan_unavailable()
    reference = matches[0]
    if (
        not reference.reference_resolved
        or reference.failure_codes != ()
        or reference.available_contract_digest != contract_digest
    ):
        raise _plan_unavailable()
    return reference


def _static_profile_identity(value: object, fields: tuple[str, ...]) -> tuple[str, ...] | None:
    identity: list[str] = []
    for field_name in fields:
        try:
            field_value = getattr_static(value, field_name)
        except Exception:
            return None
        if type(field_value) is not str:
            return None
        identity.append(field_value)
    return tuple(identity)

def _runtime_publications(custodies):
    from branespace.app.services.models.embedding.currentness import (
        _ProfileScopedModelEmbeddingRouteCurrentness,
    )

    publications = []
    for custody in custodies:
        admission = custody.admission
        published = admission.provider_currentness._published
        publications.append(None if published is None else published[0])
        for seal in admission.embedding_currentness:
            if type(seal._route) is not _ProfileScopedModelEmbeddingRouteCurrentness:
                raise _plan_unavailable()
            publications.append(seal._route._publication)
    return tuple(publications)

