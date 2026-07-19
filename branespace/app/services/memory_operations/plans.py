from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryOperationProfileValidationError,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
    validate_memory_operation_profile_id,
)
from branespace.app.services.model_embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.model_inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    handler_ready_active_capabilities,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.plugin_settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.plugin_settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capability_contracts import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.memory_operation_authority import (
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON = "Memory operation plan unavailable."


class MemoryOperationPlanError(RuntimeError):
    """Fixed host-facing failure for Memory operation-plan resolution."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObserveParticipantSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency: MemoryDependencyProfile

    def __post_init__(self) -> None:
        _validate_selection(self, capability_name=MEMORY_OBSERVE_CAPABILITY_NAME)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecallParticipantSelection:
    provider_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope: MemoryScopeProfile
    recipient: MemoryRecipientProfile
    downstream_flow: MemoryDownstreamFlowProfile
    policy: MemoryPolicyProfile
    limits: MemoryLimitsProfile
    dependency: MemoryDependencyProfile

    def __post_init__(self) -> None:
        _validate_selection(self, capability_name=MEMORY_RECALL_CAPABILITY_NAME)


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryObserveParticipant:
    selection: MemoryObserveParticipantSelection
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    binding: MemoryObserveBinding
    authority_scope: MemoryObserveAuthorityScope

    def __post_init__(self) -> None:
        _validate_prepared_participant(
            self,
            selection_type=MemoryObserveParticipantSelection,
            binding_type=MemoryObserveBinding,
            scope_type=MemoryObserveAuthorityScope,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryRecallParticipant:
    selection: MemoryRecallParticipantSelection
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    binding: MemoryRecallBinding
    authority_scope: MemoryRecallAuthorityScope

    def __post_init__(self) -> None:
        _validate_prepared_participant(
            self,
            selection_type=MemoryRecallParticipantSelection,
            binding_type=MemoryRecallBinding,
            scope_type=MemoryRecallAuthorityScope,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryObservePlan:
    caller_activation: ActivatedPluginManifestDigest
    participants: tuple[PreparedMemoryObserveParticipant, ...]

    def __post_init__(self) -> None:
        _validate_prepared_plan(
            caller_activation=self.caller_activation,
            participants=self.participants,
            participant_type=PreparedMemoryObserveParticipant,
        )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedMemoryRecallPlan:
    caller_activation: ActivatedPluginManifestDigest
    participants: tuple[PreparedMemoryRecallParticipant, ...]

    def __post_init__(self) -> None:
        _validate_prepared_plan(
            caller_activation=self.caller_activation,
            participants=self.participants,
            participant_type=PreparedMemoryRecallParticipant,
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
class _MemoryRuntimeEvidence:
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    provider_load_result: PluginRuntimeLoadResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)


def prepare_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
) -> PreparedMemoryObserveParticipant:
    try:
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        return _prepare_memory_observe_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            source=source,
        )
    except MemoryOperationPlanError:
        raise
    except Exception:
        raise _plan_unavailable() from None


def prepare_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selection: MemoryRecallParticipantSelection,
) -> PreparedMemoryRecallParticipant:
    try:
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        return _prepare_memory_recall_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            source=source,
        )
    except MemoryOperationPlanError:
        raise
    except Exception:
        raise _plan_unavailable() from None


def prepare_memory_observe_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selections: tuple[MemoryObserveParticipantSelection, ...],
) -> PreparedMemoryObservePlan:
    try:
        _validate_selection_tuple(
            selections,
            selection_type=MemoryObserveParticipantSelection,
        )
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        caller_activation = _validate_caller(
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
            source=source,
        )
        participants = tuple(
            _prepare_memory_observe_participant(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                source=source,
                caller_activation=caller_activation,
            )
            for selection in selections
        )
        return PreparedMemoryObservePlan(
            caller_activation=caller_activation,
            participants=participants,
        )
    except MemoryOperationPlanError:
        raise
    except Exception:
        raise _plan_unavailable() from None


def prepare_memory_recall_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selections: tuple[MemoryRecallParticipantSelection, ...],
) -> PreparedMemoryRecallPlan:
    try:
        _validate_selection_tuple(
            selections,
            selection_type=MemoryRecallParticipantSelection,
        )
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        caller_activation = _validate_caller(
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
            source=source,
        )
        participants = tuple(
            _prepare_memory_recall_participant(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                source=source,
                caller_activation=caller_activation,
            )
            for selection in selections
        )
        return PreparedMemoryRecallPlan(
            caller_activation=caller_activation,
            participants=participants,
        )
    except MemoryOperationPlanError:
        raise
    except Exception:
        raise _plan_unavailable() from None


def rederive_prepared_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryObserveParticipant,
) -> PreparedMemoryObserveParticipant:
    if type(prepared) is not PreparedMemoryObserveParticipant:
        raise _plan_unavailable()
    return prepare_memory_observe_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=prepared.caller_activation.plugin_id,
        selection=prepared.selection,
    )


def rederive_prepared_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryRecallParticipant,
) -> PreparedMemoryRecallParticipant:
    if type(prepared) is not PreparedMemoryRecallParticipant:
        raise _plan_unavailable()
    return prepare_memory_recall_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=prepared.caller_activation.plugin_id,
        selection=prepared.selection,
    )


def revalidate_prepared_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryObserveParticipant,
) -> PreparedMemoryObserveParticipant:
    current = rederive_prepared_memory_observe_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    if not _prepared_participant_matches(current, prepared):
        raise _plan_unavailable()
    return current


def revalidate_prepared_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryRecallParticipant,
) -> PreparedMemoryRecallParticipant:
    current = rederive_prepared_memory_recall_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    if not _prepared_participant_matches(current, prepared):
        raise _plan_unavailable()
    return current


def rederive_prepared_memory_observe_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryObservePlan,
) -> PreparedMemoryObservePlan:
    if type(prepared) is not PreparedMemoryObservePlan:
        raise _plan_unavailable()
    return prepare_memory_observe_plan(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=prepared.caller_activation.plugin_id,
        selections=tuple(participant.selection for participant in prepared.participants),
    )


def rederive_prepared_memory_recall_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryRecallPlan,
) -> PreparedMemoryRecallPlan:
    if type(prepared) is not PreparedMemoryRecallPlan:
        raise _plan_unavailable()
    return prepare_memory_recall_plan(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=prepared.caller_activation.plugin_id,
        selections=tuple(participant.selection for participant in prepared.participants),
    )


def revalidate_prepared_memory_observe_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryObservePlan,
) -> PreparedMemoryObservePlan:
    current = rederive_prepared_memory_observe_plan(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    if not _prepared_plan_matches(current, prepared):
        raise _plan_unavailable()
    return current


def revalidate_prepared_memory_recall_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedMemoryRecallPlan,
) -> PreparedMemoryRecallPlan:
    current = rederive_prepared_memory_recall_plan(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    if not _prepared_plan_matches(current, prepared):
        raise _plan_unavailable()
    return current


def _prepare_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest | None = None,
) -> PreparedMemoryObserveParticipant:
    if type(selection) is not MemoryObserveParticipantSelection:
        raise _plan_unavailable()
    evidence = _resolve_memory_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        contract_identity=_observe_contract_identity(),
        selection=selection,
        source=source,
        caller_activation=caller_activation,
    )
    return _build_memory_observe_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selection=selection,
        source=source,
        evidence=evidence,
    )


def _build_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    selection: MemoryObserveParticipantSelection,
    source: _MemorySourceEvidence,
    evidence: _MemoryRuntimeEvidence,
) -> PreparedMemoryObserveParticipant:
    if (
        type(selection) is not MemoryObserveParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
    _revalidate_dependencies(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        source=source,
        dependency=selection.dependency,
        owner_activation=evidence.provider_activation,
    )
    binding = derive_memory_observe_binding(
        caller_activation=evidence.caller_activation,
        provider=evidence.provider,
        provider_activation=evidence.provider_activation,
        provider_contract=evidence.provider_contract,
        participant_ordinal=selection.participant_ordinal,
        participant_required=selection.participant_required,
        memory_scope=selection.memory_scope,
        recipient=selection.recipient,
        downstream_flow=selection.downstream_flow,
        policy=selection.policy,
        limits=selection.limits,
        dependency=selection.dependency,
    )
    scope = MemoryObserveAuthorityScope.from_binding(binding)
    return PreparedMemoryObserveParticipant(
        selection=selection,
        caller_activation=evidence.caller_activation,
        provider=evidence.provider,
        provider_activation=evidence.provider_activation,
        provider_contract=evidence.provider_contract,
        provider_load_result=evidence.provider_load_result,
        handler=evidence.handler,
        binding=binding,
        authority_scope=scope,
    )


def _prepare_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selection: MemoryRecallParticipantSelection,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest | None = None,
) -> PreparedMemoryRecallParticipant:
    if type(selection) is not MemoryRecallParticipantSelection:
        raise _plan_unavailable()
    evidence = _resolve_memory_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        contract_identity=_recall_contract_identity(),
        selection=selection,
        source=source,
        caller_activation=caller_activation,
    )
    return _build_memory_recall_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selection=selection,
        source=source,
        evidence=evidence,
    )


def _build_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    selection: MemoryRecallParticipantSelection,
    source: _MemorySourceEvidence,
    evidence: _MemoryRuntimeEvidence,
) -> PreparedMemoryRecallParticipant:
    if (
        type(selection) is not MemoryRecallParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
    _revalidate_dependencies(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        source=source,
        dependency=selection.dependency,
        owner_activation=evidence.provider_activation,
    )
    binding = derive_memory_recall_binding(
        caller_activation=evidence.caller_activation,
        provider=evidence.provider,
        provider_activation=evidence.provider_activation,
        provider_contract=evidence.provider_contract,
        participant_ordinal=selection.participant_ordinal,
        participant_required=selection.participant_required,
        memory_scope=selection.memory_scope,
        recipient=selection.recipient,
        downstream_flow=selection.downstream_flow,
        policy=selection.policy,
        limits=selection.limits,
        dependency=selection.dependency,
    )
    scope = MemoryRecallAuthorityScope.from_binding(binding)
    return PreparedMemoryRecallParticipant(
        selection=selection,
        caller_activation=evidence.caller_activation,
        provider=evidence.provider,
        provider_activation=evidence.provider_activation,
        provider_contract=evidence.provider_contract,
        provider_load_result=evidence.provider_load_result,
        handler=evidence.handler,
        binding=binding,
        authority_scope=scope,
    )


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


def _prepare_memory_observe_participant_from_exact_evidence(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest,
    provider_evidence: _MemoryProviderRuntimeEvidence,
    selection: MemoryObserveParticipantSelection,
) -> PreparedMemoryObserveParticipant:
    if type(selection) is not MemoryObserveParticipantSelection:
        raise _plan_unavailable()
    _require_current_activation_identity(
        runtime_snapshot=runtime_snapshot,
        activation=caller_activation,
    )
    current_provider = _revalidate_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        source=source,
        evidence=provider_evidence,
    )
    evidence = _compose_memory_runtime_evidence(
        caller_activation=caller_activation,
        provider_evidence=current_provider,
    )
    return _build_memory_observe_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selection=selection,
        source=source,
        evidence=evidence,
    )


def _prepare_memory_recall_participant_from_exact_evidence(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    caller_activation: ActivatedPluginManifestDigest,
    provider_evidence: _MemoryProviderRuntimeEvidence,
    selection: MemoryRecallParticipantSelection,
) -> PreparedMemoryRecallParticipant:
    if type(selection) is not MemoryRecallParticipantSelection:
        raise _plan_unavailable()
    _require_current_activation_identity(
        runtime_snapshot=runtime_snapshot,
        activation=caller_activation,
    )
    current_provider = _revalidate_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        source=source,
        evidence=provider_evidence,
    )
    evidence = _compose_memory_runtime_evidence(
        caller_activation=caller_activation,
        provider_evidence=current_provider,
    )
    return _build_memory_recall_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selection=selection,
        source=source,
        evidence=evidence,
    )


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


def _revalidate_dependencies(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    dependency: MemoryDependencyProfile,
    owner_activation: ActivatedPluginManifestDigest,
) -> None:
    if dependency.owner_activation != owner_activation:
        raise _plan_unavailable()
    if dependency.retention_inference is not None:
        _revalidate_retention_inference(
            runtime_snapshot=runtime_snapshot,
            source=source,
            owner_activation=owner_activation,
            dependency=dependency.retention_inference,
        )
    if dependency.desired_embedding_settings_revision is not None:
        _revalidate_desired_embedding_settings(
            home=home,
            plugin_source_roots=plugin_source_roots,
            owner_activation=owner_activation,
            dependency=dependency,
        )
    for child in (dependency.query_embedding, dependency.document_embedding):
        if child is not None:
            _revalidate_embedding(
                home=home,
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                owner_activation=owner_activation,
                dependency=child,
            )


def _revalidate_desired_embedding_settings(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryDependencyProfile,
) -> None:
    revision = dependency.desired_embedding_settings_revision
    document_embedding = dependency.document_embedding
    if type(revision) is not str or type(document_embedding) is not (
        MemoryDocumentEmbeddingDependency
    ):
        raise _plan_unavailable()
    artifact = resolve_activated_plugin_settings_schema(
        home=home,
        plugin_source_roots=plugin_source_roots,
        plugin_id=owner_activation.plugin_id,
    )
    inspection = get_plugin_settings(
        home=home,
        plugin_id=owner_activation.plugin_id,
    )
    if (
        type(inspection) is not PluginSettingsInspectResult
        or type(inspection.snapshot) is not PluginSettingsSnapshotResult
    ):
        raise _plan_unavailable()
    snapshot = inspection.snapshot
    if (
        type(artifact) is not PluginSettingsSchemaArtifact
        or artifact.plugin_id != owner_activation.plugin_id
        or artifact.manifest_digest != owner_activation.manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
        or type(snapshot.revision) is not str
        or snapshot.revision != revision
    ):
        raise _plan_unavailable()
    try:
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    except PluginSettingsValidationError:
        raise _plan_unavailable() from None
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    binding = document_embedding.binding
    if (
        len(selectors) != 1
        or selectors[0].provider_id != binding.provider_id
        or selectors[0].model_id != binding.model_id
    ):
        raise _plan_unavailable()


def _revalidate_embedding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryQueryEmbeddingDependency | MemoryDocumentEmbeddingDependency,
) -> None:
    binding = dependency.binding
    if (
        binding.caller_plugin_id != owner_activation.plugin_id
        or binding.caller_activated_manifest_digest != owner_activation.manifest_digest
    ):
        raise _plan_unavailable()
    current = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=owner_activation.plugin_id,
        provider_id=binding.provider_id,
        model_id=binding.model_id,
    )
    if current != binding:
        raise _plan_unavailable()


def _revalidate_retention_inference(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    source: _MemorySourceEvidence,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryRetentionInferenceDependency,
) -> None:
    if dependency.caller_activation != owner_activation:
        raise _plan_unavailable()
    registry = runtime_snapshot.active_capabilities
    if not registry.has_plugin(owner_activation.plugin_id) or not registry.plugin_requires(
        owner_activation.plugin_id, MODEL_INFER_CAPABILITY_NAME
    ):
        raise _plan_unavailable()
    provider = _exact_provider(
        runtime_snapshot=runtime_snapshot,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=dependency.provider.provider_id,
    )
    if provider != dependency.provider:
        raise _plan_unavailable()
    handler = _exact_handler(runtime_snapshot=runtime_snapshot, provider=provider)
    provider_activation = _exact_activation(
        runtime_snapshot,
        plugin_id=provider.provider_plugin_id,
    )
    if provider_activation != dependency.provider_activation:
        raise _plan_unavailable()
    sidecar = _exact_sidecar(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        provider_activation=provider_activation,
        contract_identity=(
            dependency.provider_contract.steward_plugin_id,
            dependency.provider_contract.contract_id,
            dependency.provider_contract.contract_digest,
        ),
    )
    if sidecar != dependency.provider_contract:
        raise _plan_unavailable()
    _exact_loaded_result(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
        sidecar=sidecar,
    )
    authority = _exact_model_inference_authority(
        runtime_snapshot=runtime_snapshot,
        provider=provider,
    )
    if (
        authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise _plan_unavailable()
    if handler.accepts_context and any(
        requirement.provider_id == provider.provider_id
        for requirement in runtime_snapshot.model_inference_downstream_requirements
    ):
        raise _plan_unavailable()
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            runtime_snapshot,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=provider.provider_id,
        downstream_provider_id=None,
        downstream_requirements=runtime_snapshot.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context != dependency.binding_context:
        raise _plan_unavailable()
    model_id = dependency.authority_scope.payload["model"]["model_id"]
    current_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if current_scope != dependency.authority_scope:
        raise _plan_unavailable()
    contract_identity = (
        sidecar.steward_plugin_id,
        sidecar.contract_id,
        sidecar.contract_digest,
    )
    _require_source_activation(source=source, activation=owner_activation)
    _require_source_activation(source=source, activation=provider_activation)
    _require_exact_contract_package(source=source, contract_identity=contract_identity)
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=owner_activation.plugin_id,
        direction=CapabilityContractReferenceDirection.REQUIRES,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        contract_identity=contract_identity,
    )
    _require_exact_contract_reference(
        source=source,
        declaring_plugin_id=provider.provider_plugin_id,
        direction=CapabilityContractReferenceDirection.PROVIDES,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        contract_identity=contract_identity,
    )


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
) -> _MemorySourceEvidence:
    discovery = discover_source_plugins(source_roots)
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


def _validate_selection(
    selection: MemoryObserveParticipantSelection | MemoryRecallParticipantSelection,
    *,
    capability_name: str,
) -> None:
    try:
        validate_memory_operation_profile_id("provider_id", selection.provider_id)
    except MemoryOperationProfileValidationError:
        raise _plan_unavailable() from None
    if (
        type(selection.participant_ordinal) is not int
        or selection.participant_ordinal < 0
        or selection.participant_ordinal >= MEMORY_OPERATION_MAX_PARTICIPANTS
        or type(selection.participant_required) is not bool
        or type(selection.memory_scope) is not MemoryScopeProfile
        or type(selection.recipient) is not MemoryRecipientProfile
        or type(selection.downstream_flow) is not MemoryDownstreamFlowProfile
        or type(selection.policy) is not MemoryPolicyProfile
        or type(selection.limits) is not MemoryLimitsProfile
        or type(selection.dependency) is not MemoryDependencyProfile
        or selection.dependency.memory_capability_name != capability_name
    ):
        raise _plan_unavailable()


def _validate_selection_tuple(
    selections: object,
    *,
    selection_type: type[MemoryObserveParticipantSelection]
    | type[MemoryRecallParticipantSelection],
) -> None:
    if type(selections) is not tuple or len(selections) > MEMORY_OPERATION_MAX_PARTICIPANTS:
        raise _plan_unavailable()
    if any(type(selection) is not selection_type for selection in selections):
        raise _plan_unavailable()
    provider_ids = tuple(selection.provider_id for selection in selections)
    ordinals = tuple(selection.participant_ordinal for selection in selections)
    if len(provider_ids) != len(set(provider_ids)) or len(ordinals) != len(set(ordinals)):
        raise _plan_unavailable()


def _validate_prepared_participant(
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    *,
    selection_type: type[MemoryObserveParticipantSelection]
    | type[MemoryRecallParticipantSelection],
    binding_type: type[MemoryObserveBinding] | type[MemoryRecallBinding],
    scope_type: type[MemoryObserveAuthorityScope] | type[MemoryRecallAuthorityScope],
    capability_name: str,
) -> None:
    if (
        type(prepared) not in (PreparedMemoryObserveParticipant, PreparedMemoryRecallParticipant)
        or type(prepared.selection) is not selection_type
        or type(prepared.caller_activation) is not ActivatedPluginManifestDigest
        or type(prepared.provider) is not ActiveCapabilityProviderDescriptor
        or type(prepared.provider_activation) is not ActivatedPluginManifestDigest
        or type(prepared.provider_contract) is not ProviderContractSidecarResult
        or type(prepared.provider_load_result) is not PluginRuntimeLoadResult
        or type(prepared.handler) is not ProviderHandlerReference
        or type(prepared.binding) is not binding_type
        or type(prepared.authority_scope) is not scope_type
        or prepared.provider.capability_name != capability_name
        or prepared.selection.provider_id != prepared.provider.provider_id
        or prepared.provider_activation.plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_contract.provider_id != prepared.provider.provider_id
        or prepared.provider_contract.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_contract.capability_name != capability_name
        or prepared.provider_contract.activated_manifest_digest
        != prepared.provider_activation.manifest_digest
        or prepared.provider_contract.runtime_artifact_revision
        != prepared.provider_activation.runtime_artifact_revision
        or prepared.handler.provider_id != prepared.provider.provider_id
        or prepared.handler.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.handler.capability_name != capability_name
        or not prepared.handler.accepts_context
        or prepared.provider.risk_class is not RiskClass.HIGH
        or prepared.provider_activation.runtime_artifact_revision is None
        or prepared.selection.dependency.owner_activation != prepared.provider_activation
        or prepared.binding.caller_plugin_id != prepared.caller_activation.plugin_id
        or prepared.binding.provider_id != prepared.provider.provider_id
        or prepared.binding.provider_plugin_id != prepared.provider.provider_plugin_id
        or prepared.authority_scope.payload["binding_digest"] != prepared.binding.digest
        or prepared.provider_load_result.state is not PluginRuntimeLoadState.LOADED
        or prepared.provider_load_result.plugin_id != prepared.provider.provider_plugin_id
        or prepared.provider_load_result.provider_ids.count(prepared.provider.provider_id) != 1
        or prepared.provider_load_result.provider_handler_ids.count(prepared.provider.provider_id)
        != 1
        or prepared.provider_load_result.provider_contract_sidecars.count(
            prepared.provider_contract
        )
        != 1
    ):
        raise _plan_unavailable()
    selection = prepared.selection
    try:
        if type(prepared) is PreparedMemoryObserveParticipant:
            expected_binding = derive_memory_observe_binding(
                caller_activation=prepared.caller_activation,
                provider=prepared.provider,
                provider_activation=prepared.provider_activation,
                provider_contract=prepared.provider_contract,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=selection.dependency,
            )
            expected_scope = MemoryObserveAuthorityScope.from_binding(expected_binding)
        else:
            expected_binding = derive_memory_recall_binding(
                caller_activation=prepared.caller_activation,
                provider=prepared.provider,
                provider_activation=prepared.provider_activation,
                provider_contract=prepared.provider_contract,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=selection.dependency,
            )
            expected_scope = MemoryRecallAuthorityScope.from_binding(expected_binding)
    except Exception:
        raise _plan_unavailable() from None
    if prepared.binding != expected_binding or prepared.authority_scope != expected_scope:
        raise _plan_unavailable()


def _validate_prepared_plan(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    participants: object,
    participant_type: type[PreparedMemoryObserveParticipant]
    | type[PreparedMemoryRecallParticipant],
) -> None:
    if (
        type(caller_activation) is not ActivatedPluginManifestDigest
        or type(participants) is not tuple
    ):
        raise _plan_unavailable()
    if len(participants) > MEMORY_OPERATION_MAX_PARTICIPANTS or any(
        type(participant) is not participant_type for participant in participants
    ):
        raise _plan_unavailable()
    provider_ids = tuple(participant.selection.provider_id for participant in participants)
    ordinals = tuple(participant.selection.participant_ordinal for participant in participants)
    if (
        len(provider_ids) != len(set(provider_ids))
        or len(ordinals) != len(set(ordinals))
        or any(participant.caller_activation != caller_activation for participant in participants)
    ):
        raise _plan_unavailable()


def _prepared_participant_matches(
    current: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
) -> bool:
    if type(current) is not type(prepared) or current != prepared:
        return False
    try:
        current_handler = current.handler
        prepared_handler = prepared.handler
        return (
            type(current_handler) is ProviderHandlerReference
            and type(prepared_handler) is ProviderHandlerReference
            and current_handler.provider_id == prepared_handler.provider_id
            and current_handler.provider_plugin_id == prepared_handler.provider_plugin_id
            and current_handler.capability_name == prepared_handler.capability_name
            and current_handler.accepts_context is prepared_handler.accepts_context
            and current_handler.handler is prepared_handler.handler
        )
    except Exception:
        return False


def _prepared_plan_matches(
    current: PreparedMemoryObservePlan | PreparedMemoryRecallPlan,
    prepared: PreparedMemoryObservePlan | PreparedMemoryRecallPlan,
) -> bool:
    if (
        type(current) is not type(prepared)
        or current.caller_activation != prepared.caller_activation
        or len(current.participants) != len(prepared.participants)
    ):
        return False
    return all(
        _prepared_participant_matches(current_participant, prepared_participant)
        for current_participant, prepared_participant in zip(
            current.participants,
            prepared.participants,
            strict=True,
        )
    )


def _observe_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


def _recall_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    )


def _plan_unavailable() -> MemoryOperationPlanError:
    return MemoryOperationPlanError(MEMORY_OPERATION_PLAN_UNAVAILABLE_REASON)
