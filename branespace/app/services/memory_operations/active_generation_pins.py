from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.memory_operations.active_generation_pin_values import (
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
    _validate_prebinding_selection,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    _profile_digest,
)
from branespace.app.services.memory_operations.dtos import (
    MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
    MEMORY_LIMITS_PROFILE_SCHEMA_ID,
    MEMORY_POLICY_PROFILE_SCHEMA_ID,
    MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
)
from branespace.app.services.memory_operations.plans import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
    _MemoryRuntimeEvidence,
    _resolve_memory_prebinding_runtime_evidence,
    _revalidate_memory_prebinding_runtime_evidence,
    _source_evidence,
    _source_roots,
    prepare_memory_observe_participant,
    prepare_memory_recall_participant,
)
from branespace.app.services.memory_provider_databases.pin_reads import (
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory_provider_databases.queries import (
    _prepare_memory_active_generation_pin_database,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.plugin_settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.plugin_settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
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
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)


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


def _resolve_active_generation_pin(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    operation_nonce: str,
    capability_name: str,
    contract_identity: tuple[str, str, str],
) -> tuple[
    tuple[Path, ...],
    PluginRuntimeLoadingResult,
    _MemoryRuntimeEvidence,
    _ResolvedMemoryActiveGenerationPin,
]:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _pin_unavailable()
    roots = _source_roots(plugin_source_roots)
    runtime = mounted_runtime.loading_result
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise _pin_unavailable()
    source = _source_evidence(home=home, source_roots=roots)
    evidence = _resolve_memory_prebinding_runtime_evidence(
        runtime_snapshot=runtime,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        source=source,
        caller_activation=None,
    )
    resolver = _exact_pin_resolver(runtime, evidence)
    query = _MemoryActiveGenerationPinQuery(
        memory_scope_id=selection.memory_scope.memory_scope_id,
        operation_nonce=operation_nonce,
    )

    def resolve_with_database(provider_database: Any) -> Any:
        context = _MemoryActiveGenerationPinResolverContext(provider_database)
        try:
            return resolver.resolve(query, context)
        finally:
            context._revoke()

    (
        memory_scope_digest,
        recipient_digest,
        downstream_flow_digest,
        policy_digest,
        limits_digest,
    ) = _preflight_profile_digests(selection)
    prepared_database = _prepare_memory_active_generation_pin_database(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        caller_activated_manifest_digest=evidence.caller_activation.manifest_digest,
        provider_id=evidence.provider.provider_id,
        capability_name=evidence.provider.capability_name,
        participant_ordinal=selection.participant_ordinal,
        participant_required=selection.participant_required,
        memory_scope_digest=memory_scope_digest,
        recipient_digest=recipient_digest,
        downstream_flow_digest=downstream_flow_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        operation_nonce=query.operation_nonce,
    )

    def revalidate() -> None:
        current = _revalidate_memory_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            evidence=evidence,
        )
        current_resolver = _exact_pin_resolver(runtime, current)
        if object.__getattribute__(current_resolver, "resolver") is not (
            object.__getattribute__(resolver, "resolver")
        ):
            raise _pin_unavailable()
        _require_preflight_inputs_current(
            selection=selection,
            query=query,
            evidence=current,
            binding=prepared_database.binding,
        )

    raw_result = _read_prepared_memory_active_generation_pin_database(
        prepared=prepared_database,
        revalidate=revalidate,
        work=resolve_with_database,
    )
    return roots, runtime, evidence, _validate_pin_result(raw_result)


def _require_preflight_inputs_current(
    *,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    query: _MemoryActiveGenerationPinQuery,
    evidence: _MemoryRuntimeEvidence,
    binding: MemoryActiveGenerationPinDatabaseBinding,
) -> None:
    _validate_prebinding_selection(selection)
    if type(binding) is not MemoryActiveGenerationPinDatabaseBinding:
        raise _pin_unavailable()
    profile_digests = _preflight_profile_digests(selection)
    if (
        binding.caller_plugin_id != evidence.caller_activation.plugin_id
        or binding.caller_activated_manifest_digest != evidence.caller_activation.manifest_digest
        or binding.provider_id != evidence.provider.provider_id
        or binding.provider_id != selection.provider_id
        or binding.provider_plugin_id != evidence.provider.provider_plugin_id
        or binding.capability_name != evidence.provider.capability_name
        or binding.provider_activated_manifest_digest
        != evidence.provider_activation.manifest_digest
        or binding.provider_runtime_artifact_revision
        != evidence.provider_activation.runtime_artifact_revision
        or binding.contract_steward_plugin_id != evidence.provider_contract.steward_plugin_id
        or binding.contract_id != evidence.provider_contract.contract_id
        or binding.contract_digest != evidence.provider_contract.contract_digest
        or binding.participant_ordinal != selection.participant_ordinal
        or binding.participant_required is not selection.participant_required
        or binding.operation_nonce != query.operation_nonce
        or (
            binding.memory_scope_digest,
            binding.recipient_digest,
            binding.downstream_flow_digest,
            binding.policy_digest,
            binding.limits_digest,
        )
        != profile_digests
    ):
        raise _pin_unavailable()


def _preflight_profile_digests(
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
) -> tuple[str, str, str, str, str]:
    return (
        _profile_digest(
            schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            identity_field="memory_scope_id",
            identity=selection.memory_scope.memory_scope_id,
        ),
        _profile_digest(
            schema_id=MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
            identity_field="recipient_id",
            identity=selection.recipient.recipient_id,
        ),
        _profile_digest(
            schema_id=MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
            identity_field="downstream_flow_id",
            identity=selection.downstream_flow.downstream_flow_id,
        ),
        _profile_digest(
            schema_id=MEMORY_POLICY_PROFILE_SCHEMA_ID,
            identity_field="policy_id",
            identity=selection.policy.policy_id,
        ),
        _profile_digest(
            schema_id=MEMORY_LIMITS_PROFILE_SCHEMA_ID,
            identity_field="limits_id",
            identity=selection.limits.limits_id,
        ),
    )


def _exact_pin_resolver(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> MemoryActiveGenerationPinResolverReference:
    references = runtime.memory_active_generation_pin_resolvers
    if type(references) is not tuple:
        raise _pin_unavailable()
    identities: set[tuple[str, str, str]] = set()
    matches: list[MemoryActiveGenerationPinResolverReference] = []
    for reference in references:
        if type(reference) is not MemoryActiveGenerationPinResolverReference:
            raise _pin_unavailable()
        exact = MemoryActiveGenerationPinResolverReference(
            provider_id=object.__getattribute__(reference, "provider_id"),
            provider_plugin_id=object.__getattribute__(reference, "provider_plugin_id"),
            capability_name=object.__getattribute__(reference, "capability_name"),
            resolver=object.__getattribute__(reference, "resolver"),
        )
        identity = (
            exact.provider_id,
            exact.provider_plugin_id,
            exact.capability_name,
        )
        if identity in identities:
            raise _pin_unavailable()
        identities.add(identity)
        if identity == (
            evidence.provider.provider_id,
            evidence.provider.provider_plugin_id,
            evidence.provider.capability_name,
        ):
            matches.append(exact)
    if len(matches) != 1:
        raise _pin_unavailable()
    return matches[0]


def _resolve_active_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    resolved: _ResolvedMemoryActiveGenerationPin,
) -> ModelEmbeddingOperationBindingContext:
    if (
        resolved.state is not _MemoryActiveGenerationPinState.ACTIVE
        or type(resolved.embedding_provider_id) is not str
        or type(resolved.embedding_model_id) is not str
        or type(resolved.vector_space_digest) is not str
    ):
        raise _pin_unavailable()
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=resolved.embedding_provider_id,
        model_id=resolved.embedding_model_id,
    )
    if (
        type(binding) is not ModelEmbeddingOperationBindingContext
        or binding.vector_space_digest != resolved.vector_space_digest
    ):
        raise _pin_unavailable()
    return binding


def _resolve_desired_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> tuple[ModelEmbeddingOperationBindingContext, str]:
    artifact = resolve_activated_plugin_settings_schema(
        home=home,
        plugin_source_roots=plugin_source_roots,
        plugin_id=evidence.provider_activation.plugin_id,
    )
    if type(artifact) is not PluginSettingsSchemaArtifact:
        raise _pin_unavailable()
    inspection = get_plugin_settings(
        home=home,
        plugin_id=evidence.provider_activation.plugin_id,
    )
    if (
        type(inspection) is not PluginSettingsInspectResult
        or type(inspection.snapshot) is not PluginSettingsSnapshotResult
    ):
        raise _pin_unavailable()
    snapshot = inspection.snapshot
    if (
        artifact.plugin_id != evidence.provider_activation.plugin_id
        or artifact.manifest_digest != evidence.provider_activation.manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
        or type(snapshot.revision) is not str
    ):
        raise _pin_unavailable()
    try:
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    except PluginSettingsValidationError:
        raise _pin_unavailable() from None
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if len(selectors) != 1:
        raise _pin_unavailable()
    selector = selectors[0]
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=selector.provider_id,
        model_id=selector.model_id,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    return binding, snapshot.revision


def _require_final_participant_matches_evidence(
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    evidence: _MemoryRuntimeEvidence,
) -> None:
    if (
        type(participant) not in (PreparedMemoryRecallParticipant, PreparedMemoryObserveParticipant)
        or participant.caller_activation != evidence.caller_activation
        or participant.provider != evidence.provider
        or participant.provider_activation != evidence.provider_activation
        or participant.provider_contract != evidence.provider_contract
        or participant.provider_load_result != evidence.provider_load_result
        or participant.handler.provider_id != evidence.handler.provider_id
        or participant.handler.provider_plugin_id != evidence.handler.provider_plugin_id
        or participant.handler.capability_name != evidence.handler.capability_name
        or participant.handler.handler is not evidence.handler.handler
    ):
        raise _pin_unavailable()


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


__all__: tuple[str, ...] = ()
