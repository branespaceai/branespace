from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_current_memory_observe_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.invocation_events import (
    _ProvenMemoryOperationIntent,
    _record_memory_operation_outcome,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MaterializedMemoryObserveParticipant,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDocumentEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryObserveProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryObserveDatabaseEvidenceState,
    _MemoryOperationDatabaseFacetOperation,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _COMMAND_ORIGINS,
    _OBSERVE_UNAVAILABLE_REASON,
    _OUTER_AUTHORITY_DENIED,
    _RESULT_REASONS,
    _CurrentMemoryObserveState,
    _inspect_current_participant,
    _inspect_outer_revalidation,
    _inspect_profile_revalidation,
    _MemoryObserveContextSnapshot,
    _MemoryObserveParticipantInvocationResult,
    _same_prepared_observe_participant,
)
from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.app.services.models.inference.bound_invocations import (
    _preseal_model_inference_child,
    _PresealedModelInferenceChild,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.memory.memory_operations import MemoryObserveResponse
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

if TYPE_CHECKING:
    from branespace.app.services.memory.operation_invocations.observe_context import (
        _MemoryObserveContextController,
    )

__all__: tuple[str, ...] = ()


def _validate_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    revalidate_outer_flow: Callable[[], str | None],
    profile_owner=None,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    if (
        type(plugin_source_roots) is not tuple
        or any(not isinstance(root, Path) or not root.is_dir() for root in plugin_source_roots)
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(participant) is not PreparedMemoryObserveParticipant
        or type(envelope) is not _SealedMemoryObserveEnvelope
        or type(command_origin) is not str
        or command_origin not in (*_COMMAND_ORIGINS, "remote.channel")
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError
    envelope.__post_init__()
    if type(operation_id) is not str or str(UUID(operation_id)) != operation_id:
        raise ValueError
    if command_origin == "remote.channel":
        if type(profile_owner) is not _PreparedMemoryObserveProfileCoordination:
            raise ValueError
        profile_owner._require_remote_channel_origin()
    return resolved_home, tuple(Path(root) for root in plugin_source_roots)


def _revalidate_memory_observe_profile_lane(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    participant: PreparedMemoryObserveParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    """Recheck one exact profile lane, its grant, and the owning agent flow."""

    try:
        if type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination:
            return "unavailable"
        snapshot = prepared_owner._participant_snapshot(participant)
        metadata = participant if snapshot is None else snapshot._materialize()
        lane_custody._revalidate_claimed_semantic_currentness(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return "unavailable"
    grant_state = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=metadata,
        runtime_snapshot=mounted_runtime.loading_result,
    )
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryObserveState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if outer_state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    try:
        lane_custody._revalidate_claimed_semantic_currentness(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return "unavailable"
    final_grant = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=metadata,
        runtime_snapshot=mounted_runtime.loading_result,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _profile_revalidation_result_state(
    callback: Callable[[], str | None],
) -> str | None:
    state = _inspect_profile_revalidation(callback)
    if state is _CurrentMemoryObserveState.READY:
        return None
    if state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    return "unavailable"


def _retention_inference_child(
    participant: PreparedMemoryObserveParticipant,
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
) -> _PresealedModelInferenceChild | None:
    dependency = participant.selection.dependency.retention_inference
    if dependency is None:
        return None
    if type(dependency) is not MemoryRetentionInferenceDependency:
        raise ValueError
    runtime = mounted_runtime.loading_result_for_host(
        app_home=app_home, source_roots=plugin_source_roots
    )
    publication = runtime._publication_metadata
    child = _preseal_model_inference_child(
        caller_activation=dependency.caller_activation,
        provider=dependency.provider,
        provider_activation=dependency.provider_activation,
        provider_contract=dependency.provider_contract,
        authority_scope=dependency.authority_scope,
        loading_result=runtime,
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        storage_provider=None if publication is None else publication.storage_provider,
    )
    if child.binding_context != dependency.binding_context:
        raise ValueError
    return child


def _document_embedding_child(
    participant: PreparedMemoryObserveParticipant,
) -> _PresealedModelEmbeddingChild | None:
    dependency = participant.selection.dependency.document_embedding
    if dependency is None:
        return None
    if type(dependency) is not MemoryDocumentEmbeddingDependency:
        raise ValueError
    return _PresealedModelEmbeddingChild(
        binding=dependency.binding,
        authority_scope=dependency.authority_scope,
        purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
    )


def _pre_handler_gate(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    operation_participant: PreparedMemoryObserveParticipant,
    revalidate_outer_flow: Callable[[], str | None],
    input_owner=None,
) -> str | None:
    if type(operation_participant) is not PreparedMemoryObserveParticipant:
        return "unavailable"
    if not _same_prepared_observe_participant(operation_participant, participant):
        return "authority_denied"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
        input_owner=input_owner,
    )
    if current.state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if outer_state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
        input_owner=input_owner,
    )
    if current.state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    if not _same_prepared_observe_participant(
        current.participant,
        operation_participant,
    ) or not _same_prepared_observe_participant(current.participant, participant):
        return "authority_denied"
    # The exact owner just consumed this same scoped grant after the outer
    # callback. Only pure participant comparisons intervene here.
    if input_owner is not None:
        return None
    final_grant = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=current.participant,
        runtime_snapshot=mounted_runtime.loading_result,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return "authority_denied"
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _post_intent_current_failure_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    input_owner=None,
) -> str:
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
        input_owner=input_owner,
    )
    return (
        "authority_denied" if current.state is _CurrentMemoryObserveState.DENIED else "unavailable"
    )


def _provider_attempt_state(
    *,
    handler_failed: bool,
    raw_response: object,
    context_snapshot: _MemoryObserveContextSnapshot,
    database_state: _MemoryObserveDatabaseEvidenceState,
) -> str | None:
    if database_state is _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN:
        return "outcome_unknown"
    escaped = (
        inspect.isawaitable(raw_response)
        or inspect.isgenerator(raw_response)
        or inspect.isasyncgen(raw_response)
    )
    if database_state is _MemoryObserveDatabaseEvidenceState.READY and (
        context_snapshot.failure_state is not None or handler_failed or escaped
    ):
        return "outcome_unknown"
    if context_snapshot.failure_state is not None:
        return context_snapshot.failure_state
    if handler_failed or escaped:
        return "provider_failed"
    return None


def _embedding_generation_completion_state(
    *,
    response: MemoryObserveResponse,
    context_snapshot: _MemoryObserveContextSnapshot,
    database_state: _MemoryObserveDatabaseEvidenceState,
) -> str | None:
    if (
        context_snapshot.embedding_generation_state is not None
        and response.disposition == "retained"
        and (
            context_snapshot.document_embedding_attempt_count != 1
            or not context_snapshot.document_embedding_succeeded
            or not context_snapshot.generation_confirmed_after_embedding
        )
    ):
        return (
            "outcome_unknown"
            if database_state is _MemoryObserveDatabaseEvidenceState.READY
            else "provider_failed"
        )
    return None


def _validated_response(raw_response: object) -> MemoryObserveResponse:
    if type(raw_response) is MemoryObserveResponse:
        return MemoryObserveResponse.from_payload(raw_response.payload)
    return MemoryObserveResponse.from_payload(raw_response)


def _record_terminal_result(
    *,
    intent: _ProvenMemoryOperationIntent,
    state: str,
    response: MemoryObserveResponse | None = None,
) -> _MemoryObserveParticipantInvocationResult:
    outcome_state, outcome_reason, disposition = _terminal_fact(state, response=response)
    try:
        _record_memory_operation_outcome(
            intent=intent,
            outcome_state=outcome_state,
            outcome_reason=outcome_reason,
            recall_item_count=None,
            observe_disposition=disposition,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result(
            "outcome_unknown" if state in {"succeeded", "outcome_unknown"} else "unavailable"
        )
    return _result(state, response=response if state == "succeeded" else None)


def _terminal_fact(
    state: str,
    *,
    response: MemoryObserveResponse | None,
) -> tuple[str, str, str | None]:
    if state == "succeeded" and type(response) is MemoryObserveResponse:
        return "success", MEMORY_OBSERVE_SUCCEEDED_REASON, response.disposition
    if response is not None:
        raise ValueError(_OBSERVE_UNAVAILABLE_REASON)
    if state == "authority_denied":
        return "failed", MEMORY_OPERATION_AUTHORITY_DENIED_REASON, None
    if state == "unavailable":
        return "failed", MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON, None
    if state == "provider_failed":
        return "failed", MEMORY_OPERATION_PROVIDER_FAILED_REASON, None
    if state == "response_invalid":
        return "failed", MEMORY_OPERATION_RESPONSE_INVALID_REASON, None
    if state == "outcome_unknown":
        return "outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON, None
    raise ValueError(_OBSERVE_UNAVAILABLE_REASON)


def _revoke_admitted_observe_no_raise(
    admitted: _MaterializedMemoryObserveParticipant
    | _CertifiedUnpinnedMemoryObserveParticipant
    | None,
) -> None:
    if type(admitted) not in (
        _MaterializedMemoryObserveParticipant,
        _CertifiedUnpinnedMemoryObserveParticipant,
    ):
        return
    try:
        active_pin = object.__getattribute__(admitted, "_active_pin")
    except BaseException:
        active_pin = None
    if type(active_pin) is _VolatileMemoryActiveGenerationPin:
        with suppress(BaseException):
            active_pin._revoke()
    try:
        claim = object.__getattribute__(admitted, "_claim")
    except BaseException:
        claim = None
    if type(claim) is _VolatileMemorySemanticInvocationClaim:
        with suppress(BaseException):
            claim._revoke()


def _freeze_database_after_gate(operation: _MemoryOperationDatabaseFacetOperation) -> None:
    try:
        operation.freeze_and_revoke()
    except Exception:
        return


def _interrupt_no_raise(
    controller: _MemoryObserveContextController | None,
    operation: _MemoryOperationDatabaseFacetOperation,
) -> None:
    if controller is not None:
        with suppress(BaseException):
            controller.interrupt()
    try:
        operation.interrupt_and_revoke()
    except BaseException:
        return


def _result(
    state: str,
    *,
    response: MemoryObserveResponse | None = None,
) -> _MemoryObserveParticipantInvocationResult:
    return _MemoryObserveParticipantInvocationResult(
        invocation_state=state,
        invocation_reason=_RESULT_REASONS[state],
        response=response,
    )
