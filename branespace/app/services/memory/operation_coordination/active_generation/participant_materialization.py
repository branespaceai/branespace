from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinQuery,
    _MemoryActiveGenerationPinResolverContext,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _ResolvedMemoryActiveGenerationPin,
    _revoke_resolved_pin_no_raise,
    _snapshot_prebinding_selection,
    _validate_operation_nonce,
    _validate_pin_result,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MemoryProfileAdmissionFence,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _current_memory_profile_runtime_evidence,
    _exact_memory_profile_pin_resolver_or_none,
    _exact_pin_resolver_or_none,
    _MemoryProfileCallbackCurrentness,
    _observe_contract_identity,
    _preflight_profile_digests,
    _recall_contract_identity,
    _require_final_participant_matches_evidence,
    _require_memory_profile_selected_resolver_current,
    _require_preflight_inputs_current,
    _resolve_active_embedding_binding,
    _resolve_active_embedding_binding_profile,
    _resolve_active_generation_pin,
    _resolve_desired_embedding_binding,
    _resolve_desired_embedding_binding_profile,
    _revalidate_memory_profile_callback_host,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    _prepare_memory_observe_profile_participant,
    _prepare_memory_recall_profile_participant,
    _require_prepared_memory_profile_participant_current,
    prepare_memory_observe_participant,
    prepare_memory_recall_participant,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _MemoryRuntimeEvidence,
    _revalidate_memory_prebinding_runtime_evidence,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_profile_active_generation_pin_database,
)
from branespace.app.services.models.embedding.bindings import (
    _ProfileScopedModelEmbeddingBindingCurrentness,
    _revalidate_profile_scoped_model_embedding_operation_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)


def _materialize_memory_recall_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> tuple[
    _MaterializedMemoryRecallParticipant,
    tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...],
]:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(evidence) is not _MemoryRuntimeEvidence:
            raise _pin_unavailable()
        resolved = _resolve_memory_profile_active_generation_pin(
            fence=fence,
            selection=selection,
            operation_nonce=operation_nonce,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        evidence = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
            host_observations=fence.host_observations,
        )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        query_embedding = None
        embedding_currentness: tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...] = ()
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            fence.revalidate_host()

            revalidate_embedding_host = _MemoryProfileCallbackCurrentness(
                    fence=fence,
                    selection=selection,
                    provider_currentness=provider_currentness,
                    retention_currentness=retention_currentness,
                    evidence=evidence,
                    selected_resolver=selected_resolver,
                    selected_resolver_callable=selected_resolver_callable,
            )

            embedding_binding, embedding_seal = _resolve_active_embedding_binding_profile(
                mounted_runtime=fence.mounted_runtime,
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                resolved=resolved,
                host_revalidate=revalidate_embedding_host,
            )
            query_embedding = MemoryQueryEmbeddingDependency(embedding_binding)
            embedding_currentness = (embedding_seal,)
            _require_memory_profile_selected_resolver_current(
                runtime=fence.runtime,
                evidence=evidence,
                selected_resolver=selected_resolver,
                selected_resolver_callable=selected_resolver_callable,
            )
            fence.revalidate_host()
        dependency = MemoryDependencyProfile.for_recall(
            selection.dependency_id,
            evidence.provider_activation,
            query_embedding=query_embedding,
        )
        published = provider_currentness._published
        publications = (*fence.admission_lease._runtime_publications(),
                        None if published is None else published[0],
                        *(seal._route._publication for seal in embedding_currentness))
        with fence.host_read(publications, read_settings=False) as (session, observed):
            participant = _prepare_memory_recall_profile_participant(
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                caller_activation=fence.caller_activation,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                selection=MemoryRecallParticipantSelection(
                    provider_id=selection.provider_id,
                    participant_ordinal=selection.participant_ordinal,
                    participant_required=selection.participant_required,
                    memory_scope=selection.memory_scope,
                    recipient=selection.recipient,
                    downstream_flow=selection.downstream_flow,
                    policy=selection.policy,
                    limits=selection.limits,
                    dependency=dependency,
                ),
                sealed_embedding_binding=(
                    None if not embedding_currentness else embedding_currentness[0].binding
                ),
                storage_session=session,
                runtime_observation=observed,
            )
            fence.revalidate(runtime_observation=observed)
            for embedding_seal in embedding_currentness:
                _revalidate_profile_scoped_model_embedding_operation_binding(
                    plugin_source_roots=fence.plugin_source_roots,
                    runtime_snapshot=fence.runtime,
                    seal=embedding_seal,
                    storage_session=session if observed is None else None,
                    runtime_observation=observed,
                )
        return (
            _MaterializedMemoryRecallParticipant(
                participant=participant,
                operation_nonce=_validate_operation_nonce(operation_nonce),
                pin_state=resolved.state,
                _active_pin=resolved._active_pin,
            ),
            embedding_currentness,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _materialize_memory_observe_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> tuple[
    _MaterializedMemoryObserveParticipant,
    tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...],
]:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(evidence) is not _MemoryRuntimeEvidence:
            raise _pin_unavailable()
        resolved = _resolve_memory_profile_active_generation_pin(
            fence=fence,
            selection=selection,
            operation_nonce=operation_nonce,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        evidence = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
            host_observations=fence.host_observations,
        )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        fence.revalidate_host()

        revalidate_embedding_host = _MemoryProfileCallbackCurrentness(
                fence=fence,
                selection=selection,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                evidence=evidence,
                selected_resolver=selected_resolver,
                selected_resolver_callable=selected_resolver_callable,
        )

        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            embedding_binding, embedding_seal = _resolve_active_embedding_binding_profile(
                mounted_runtime=fence.mounted_runtime,
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                resolved=resolved,
                host_revalidate=revalidate_embedding_host,
            )
            desired_embedding_settings_revision = None
        else:
            (
                embedding_binding,
                desired_embedding_settings_revision,
                embedding_seal,
            ) = _resolve_desired_embedding_binding_profile(
                mounted_runtime=fence.mounted_runtime,
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                host_revalidate=revalidate_embedding_host,
            )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        fence.revalidate_host()
        dependency = MemoryDependencyProfile.for_observe(
            selection.dependency_id,
            evidence.provider_activation,
            retention_inference=selection.retention_inference,
            document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
            desired_embedding_settings_revision=desired_embedding_settings_revision,
        )
        published = provider_currentness._published
        publications = (*fence.admission_lease._runtime_publications(),
                        None if published is None else published[0],
                        *(seal._route._publication for seal in (embedding_seal,)))
        with fence.host_read(
            publications, read_settings=dependency.desired_embedding_settings_revision is not None,
        ) as (session, observed):
            participant = _prepare_memory_observe_profile_participant(
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                caller_activation=fence.caller_activation,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                selection=MemoryObserveParticipantSelection(
                    provider_id=selection.provider_id,
                    participant_ordinal=selection.participant_ordinal,
                    participant_required=selection.participant_required,
                    memory_scope=selection.memory_scope,
                    recipient=selection.recipient,
                    downstream_flow=selection.downstream_flow,
                    policy=selection.policy,
                    limits=selection.limits,
                    dependency=dependency,
                ),
                sealed_embedding_binding=embedding_seal.binding,
                storage_session=session,
                runtime_observation=observed,
            )
            fence.revalidate(runtime_observation=observed)
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                seal=embedding_seal,
                storage_session=session if observed is None else None,
                runtime_observation=observed,
            )
        return (
            _MaterializedMemoryObserveParticipant(
                participant=participant,
                operation_nonce=_validate_operation_nonce(operation_nonce),
                pin_state=resolved.state,
                _active_pin=resolved._active_pin,
            ),
            (embedding_seal,),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _certify_unpinned_memory_recall_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
) -> _CertifiedUnpinnedMemoryRecallParticipant:
    dependency = MemoryDependencyProfile.for_recall(
        selection.dependency_id,
        evidence.provider_activation,
        query_embedding=None,
    )
    published = provider_currentness._published
    with fence.host_runtime((None if published is None else published[0],)) as observed:
        participant = _prepare_memory_recall_profile_participant(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=MemoryRecallParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
            sealed_embedding_binding=None,
            runtime_observation=observed,
        )
        current = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
            runtime_observation=observed,
            host_observations=fence.host_observations,
        )
        if _exact_memory_profile_pin_resolver_or_none(fence.runtime, current) is not None:
            raise _pin_unavailable()
        _require_prepared_memory_profile_participant_current(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            participant=participant,
            sealed_embedding_binding=None,
            runtime_observation=observed,
        )
    return _CertifiedUnpinnedMemoryRecallParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _certify_unpinned_memory_observe_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    require_resolver_absent: bool,
) -> _CertifiedUnpinnedMemoryObserveParticipant:
    if type(require_resolver_absent) is not bool:
        raise _pin_unavailable()
    dependency = MemoryDependencyProfile.for_observe(
        selection.dependency_id,
        evidence.provider_activation,
        retention_inference=selection.retention_inference,
        document_embedding=None,
    )
    published = provider_currentness._published
    with fence.host_runtime((None if published is None else published[0],)) as observed:
        participant = _prepare_memory_observe_profile_participant(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=MemoryObserveParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
            sealed_embedding_binding=None,
            runtime_observation=observed,
        )
        current = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
            runtime_observation=observed,
            host_observations=fence.host_observations,
        )
        if (
            require_resolver_absent
            and _exact_memory_profile_pin_resolver_or_none(fence.runtime, current) is not None
        ):
            raise _pin_unavailable()
        _require_prepared_memory_profile_participant_current(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            participant=participant,
            sealed_embedding_binding=None,
            runtime_observation=observed,
        )
    return _CertifiedUnpinnedMemoryObserveParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _resolve_memory_profile_active_generation_pin(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> _ResolvedMemoryActiveGenerationPin:
    if (
        type(selected_resolver) is not MemoryActiveGenerationPinResolverReference
        or object.__getattribute__(selected_resolver, "resolver") is not selected_resolver_callable
    ):
        raise _pin_unavailable()
    _revalidate_memory_profile_callback_host(
        fence=fence,
        selection=selection,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        evidence=evidence,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
        host_observations=fence.host_observations,
    )
    query = _MemoryActiveGenerationPinQuery(
        memory_scope_id=selection.memory_scope.memory_scope_id,
        operation_nonce=operation_nonce,
    )

    def resolve_with_database(provider_database: Any) -> Any:
        context = _MemoryActiveGenerationPinResolverContext(provider_database)
        try:
            return selected_resolver_callable(query, context)
        finally:
            context._revoke()

    (
        memory_scope_digest,
        recipient_digest,
        downstream_flow_digest,
        policy_digest,
        limits_digest,
    ) = _preflight_profile_digests(selection)
    published = provider_currentness._published
    with fence.host_runtime((None if published is None else published[0],)) as observed:
        prepared_database = _prepare_memory_profile_active_generation_pin_database(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            mounted_runtime=fence.mounted_runtime,
            caller_plugin_id=fence.caller_activation.plugin_id,
            caller_activated_manifest_digest=fence.caller_activation.manifest_digest,
            provider_currentness=provider_currentness,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope_digest=memory_scope_digest,
            recipient_digest=recipient_digest,
            downstream_flow_digest=downstream_flow_digest,
            policy_digest=policy_digest,
            limits_digest=limits_digest,
            operation_nonce=query.operation_nonce,
            runtime_observation=observed,
        )

    def revalidate(storage_session=None) -> None:
        _revalidate_memory_profile_callback_host(
            fence=fence,
            selection=selection,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
            storage_session=storage_session,
        )
        _require_preflight_inputs_current(
            selection=selection,
            query=query,
            evidence=evidence,
            binding=prepared_database.binding,
        )

    raw_result = _read_prepared_memory_profile_active_generation_pin_database(
        prepared=prepared_database,
        memory_scope_id=query.memory_scope_id,
        revalidate=revalidate,
        revalidate_in_storage=revalidate,
        work=resolve_with_database,
    )
    _revalidate_memory_profile_callback_host(
        fence=fence,
        selection=selection,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        evidence=evidence,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
        host_observations=fence.host_observations,
    )
    _require_preflight_inputs_current(
        selection=selection,
        query=query,
        evidence=evidence,
        binding=prepared_database.binding,
    )
    fence.revalidate_host()
    return _validate_pin_result(raw_result)


def _materialize_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryRecallParticipant:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence, resolved = _resolve_active_generation_pin(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            operation_nonce=operation_nonce,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
        )
        query_embedding = None
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            query_embedding = MemoryQueryEmbeddingDependency(
                _resolve_active_embedding_binding(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=runtime,
                    evidence=evidence,
                    resolved=resolved,
                )
            )
        dependency = MemoryDependencyProfile.for_recall(
            selection.dependency_id,
            evidence.provider_activation,
            query_embedding=query_embedding,
        )
        participant = prepare_memory_recall_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            selection=MemoryRecallParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
        )
        _require_final_participant_matches_evidence(participant, evidence)
        return _MaterializedMemoryRecallParticipant(
            participant=participant,
            operation_nonce=_validate_operation_nonce(operation_nonce),
            pin_state=resolved.state,
            _active_pin=resolved._active_pin,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _materialize_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryObserveParticipant:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence, resolved = _resolve_active_generation_pin(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            operation_nonce=operation_nonce,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
        )
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            embedding_binding = _resolve_active_embedding_binding(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                evidence=evidence,
                resolved=resolved,
            )
            desired_embedding_settings_revision = None
        else:
            (
                embedding_binding,
                desired_embedding_settings_revision,
            ) = _resolve_desired_embedding_binding(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                evidence=evidence,
            )
        dependency = MemoryDependencyProfile.for_observe(
            selection.dependency_id,
            evidence.provider_activation,
            retention_inference=selection.retention_inference,
            document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
            desired_embedding_settings_revision=(desired_embedding_settings_revision),
        )
        participant = prepare_memory_observe_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            selection=MemoryObserveParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
        )
        _require_final_participant_matches_evidence(participant, evidence)
        return _MaterializedMemoryObserveParticipant(
            participant=participant,
            operation_nonce=_validate_operation_nonce(operation_nonce),
            pin_state=resolved.state,
            _active_pin=resolved._active_pin,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _certify_unpinned_memory_recall_participant(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _CertifiedUnpinnedMemoryRecallParticipant:
    dependency = MemoryDependencyProfile.for_recall(
        selection.dependency_id,
        evidence.provider_activation,
        query_embedding=None,
    )
    participant = prepare_memory_recall_participant(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        selection=MemoryRecallParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
    )
    _require_final_participant_matches_evidence(participant, evidence)
    current = _revalidate_memory_prebinding_runtime_evidence(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        evidence=evidence,
    )
    if _exact_pin_resolver_or_none(runtime, current) is not None:
        raise _pin_unavailable()
    _require_final_participant_matches_evidence(participant, current)
    return _CertifiedUnpinnedMemoryRecallParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _certify_unpinned_memory_observe_participant(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    require_resolver_absent: bool,
) -> _CertifiedUnpinnedMemoryObserveParticipant:
    if type(require_resolver_absent) is not bool:
        raise _pin_unavailable()
    dependency = MemoryDependencyProfile.for_observe(
        selection.dependency_id,
        evidence.provider_activation,
        retention_inference=selection.retention_inference,
        document_embedding=None,
    )
    participant = prepare_memory_observe_participant(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        selection=MemoryObserveParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
    )
    _require_final_participant_matches_evidence(participant, evidence)
    current = _revalidate_memory_prebinding_runtime_evidence(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        evidence=evidence,
    )
    if require_resolver_absent and _exact_pin_resolver_or_none(runtime, current) is not None:
        raise _pin_unavailable()
    _require_final_participant_matches_evidence(participant, current)
    return _CertifiedUnpinnedMemoryObserveParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


__all__: tuple[str, ...] = ()
