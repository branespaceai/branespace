from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _discover_memory_provider_sources,
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
    _profile_memory_runtime_evidence,
    _revalidate_dependencies,
    _revalidate_profile_dependencies,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryOperationPlanError,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
    _observe_contract_identity,
    _plan_unavailable,
    _prepared_participant_matches,
    _prepared_plan_matches,
    _recall_contract_identity,
    _validate_selection_tuple,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _compose_memory_runtime_evidence,
    _MemoryProviderRuntimeEvidence,
    _MemoryRuntimeEvidence,
    _MemorySourceEvidence,
    _require_current_activation_identity,
    _resolve_memory_runtime_evidence,
    _revalidate_memory_provider_prebinding_runtime_evidence,
    _source_evidence,
    _source_roots,
    _validate_caller,
)
from branespace.app.services.models.embedding.bindings import ModelEmbeddingOperationBindingContext
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery


def prepare_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryObserveParticipant:
    try:
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        return _prepare_memory_observe_participant(
            _before_current_facts=_before_current_facts,
            _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryRecallParticipant:
    try:
        roots = _source_roots(plugin_source_roots)
        source = _source_evidence(home=home, source_roots=roots)
        return _prepare_memory_recall_participant(
            _before_current_facts=_before_current_facts,
            _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryObserveParticipant:
    if type(prepared) is not PreparedMemoryObserveParticipant:
        raise _plan_unavailable()
    return prepare_memory_observe_participant(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryRecallParticipant:
    if type(prepared) is not PreparedMemoryRecallParticipant:
        raise _plan_unavailable()
    return prepare_memory_recall_participant(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryObserveParticipant:
    current = rederive_prepared_memory_observe_participant(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryRecallParticipant:
    current = rederive_prepared_memory_recall_participant(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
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
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryObserveParticipant:
    if (
        type(selection) is not MemoryObserveParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
    _revalidate_dependencies(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        source=source,
        dependency=selection.dependency,
        owner_activation=evidence.provider_activation,
    )
    return _assemble_memory_observe_participant(
        selection=selection,
        evidence=evidence,
    )


def _assemble_memory_observe_participant(
    *,
    selection: MemoryObserveParticipantSelection,
    evidence: _MemoryRuntimeEvidence,
) -> PreparedMemoryObserveParticipant:
    if (
        type(selection) is not MemoryObserveParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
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
    _before_current_facts=None,
    _read_current_facts=None,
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
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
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
    _before_current_facts=None,
    _read_current_facts=None,
) -> PreparedMemoryRecallParticipant:
    if (
        type(selection) is not MemoryRecallParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
    _revalidate_dependencies(
        _before_current_facts=_before_current_facts,
        _read_current_facts=_read_current_facts,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        source=source,
        dependency=selection.dependency,
        owner_activation=evidence.provider_activation,
    )
    return _assemble_memory_recall_participant(
        selection=selection,
        evidence=evidence,
    )


def _assemble_memory_recall_participant(
    *,
    selection: MemoryRecallParticipantSelection,
    evidence: _MemoryRuntimeEvidence,
) -> PreparedMemoryRecallParticipant:
    if (
        type(selection) is not MemoryRecallParticipantSelection
        or type(evidence) is not _MemoryRuntimeEvidence
        or selection.provider_id != evidence.provider.provider_id
        or selection.dependency.owner_activation != evidence.provider_activation
    ):
        raise _plan_unavailable()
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


def _prepare_memory_observe_profile_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_activation: ActivatedPluginManifestDigest,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    selection: MemoryObserveParticipantSelection,
    sealed_embedding_binding: ModelEmbeddingOperationBindingContext | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
    settings_observation=None,
) -> PreparedMemoryObserveParticipant:
    if _source_discovery is None:
        _source_discovery = _discover_memory_provider_sources(provider_currentness)
    evidence = _profile_memory_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_activation=caller_activation,
        provider_currentness=provider_currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session if runtime_observation is None else None,
        runtime_observation=runtime_observation,
    )
    _revalidate_profile_dependencies(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        owner_activation=evidence.provider_activation,
        dependency=selection.dependency,
        sealed_embedding_binding=sealed_embedding_binding,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
        settings_observation=settings_observation,
    )
    return _assemble_memory_observe_participant(
        selection=selection,
        evidence=evidence,
    )


def _prepare_memory_recall_profile_participant(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_activation: ActivatedPluginManifestDigest,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    selection: MemoryRecallParticipantSelection,
    sealed_embedding_binding: ModelEmbeddingOperationBindingContext | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
    settings_observation=None,
) -> PreparedMemoryRecallParticipant:
    if _source_discovery is None:
        _source_discovery = _discover_memory_provider_sources(provider_currentness)
    evidence = _profile_memory_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_activation=caller_activation,
        provider_currentness=provider_currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session if runtime_observation is None else None,
        runtime_observation=runtime_observation,
    )
    _revalidate_profile_dependencies(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        owner_activation=evidence.provider_activation,
        dependency=selection.dependency,
        sealed_embedding_binding=sealed_embedding_binding,
        _source_discovery=_source_discovery,
        storage_session=storage_session,
        runtime_observation=runtime_observation,
        settings_observation=settings_observation,
    )
    return _assemble_memory_recall_participant(
        selection=selection,
        evidence=evidence,
    )


def _require_prepared_memory_profile_participant_current(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_activation: ActivatedPluginManifestDigest,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    sealed_embedding_binding: ModelEmbeddingOperationBindingContext | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    storage_session=None,
    runtime_observation=None,
    settings_observation=None,
) -> None:
    # This whole reconstruction is callback-free. A caller may supply only its
    # own fresh discovery from the same validation boundary, never sealed state.
    if _source_discovery is None:
        _source_discovery = _discover_memory_provider_sources(provider_currentness)
    evidence = _profile_memory_runtime_evidence(
        runtime_snapshot=runtime_snapshot,
        caller_activation=caller_activation,
        provider_currentness=provider_currentness,
        _source_discovery=_source_discovery,
        storage_session=storage_session if runtime_observation is None else None,
        runtime_observation=runtime_observation,
    )
    if type(participant) is PreparedMemoryObserveParticipant:
        expected = _prepare_memory_observe_profile_participant(
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            caller_activation=caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=participant.selection,
            sealed_embedding_binding=sealed_embedding_binding,
            _source_discovery=_source_discovery,
            storage_session=storage_session,
            runtime_observation=runtime_observation,
            settings_observation=settings_observation,
        )
    elif type(participant) is PreparedMemoryRecallParticipant:
        expected = _prepare_memory_recall_profile_participant(
            home=home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            caller_activation=caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=participant.selection,
            sealed_embedding_binding=sealed_embedding_binding,
            _source_discovery=_source_discovery,
            storage_session=storage_session,
            runtime_observation=runtime_observation,
            settings_observation=settings_observation,
        )
    else:
        raise _plan_unavailable()
    if (
        participant.caller_activation is not caller_activation
        or participant != expected
        or participant.provider != evidence.provider
        or participant.provider_activation != evidence.provider_activation
        or participant.provider_contract != evidence.provider_contract
        or participant.provider_load_result != evidence.provider_load_result
        or object.__getattribute__(participant.handler, "handler")
        is not provider_currentness._handler_callable
    ):
        raise _plan_unavailable()
