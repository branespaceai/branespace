from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_current_memory_recall_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.invocation_events import (
    _ProvenMemoryOperationIntent,
    _record_memory_operation_outcome,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryOperationDatabaseFacetOperation,
    _MemoryRecallDatabaseEvidenceState,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _COMMAND_ORIGINS,
    _OUTER_AUTHORITY_DENIED,
    _RECALL_UNAVAILABLE_REASON,
    _RESULT_REASONS,
    _CurrentMemoryRecallState,
    _inspect_current_participant,
    _inspect_outer_revalidation,
    _inspect_profile_revalidation,
    _MemoryRecallContextSnapshot,
    _MemoryRecallParticipantInvocationResult,
    _same_prepared_recall_participant,
)
from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
    MEMORY_RECALL_REVEAL_DENIED_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OPERATION_SCHEMA_VERSION,
    MemoryRecallRequest,
    MemoryRecallResponse,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_QUERY_PURPOSE
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

if TYPE_CHECKING:
    from branespace.app.services.memory.operation_invocations.recall_context import (
        _MemoryRecallContextController,
    )

__all__: tuple[str, ...] = ()


def _validate_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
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
        or type(participant) is not PreparedMemoryRecallParticipant
        or type(text_inputs) is not tuple
        or type(command_origin) is not str
        or command_origin not in (*_COMMAND_ORIGINS, "remote.channel")
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError
    for value in (operation_id, parent_operation_id):
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    if command_origin == "remote.channel":
        if type(profile_owner) is not _PreparedMemoryRecallProfileCoordination:
            raise ValueError
        profile_owner._require_remote_channel_origin()
    return resolved_home, tuple(Path(root) for root in plugin_source_roots)


def _revalidate_memory_recall_profile_lane(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody,
    participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    """Recheck one exact profile lane, its grant, and the owning agent flow."""

    try:
        if type(prepared_owner) is not _PreparedMemoryRecallProfileCoordination:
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
    grant_state = _inspect_current_memory_recall_authority(
        app_home=app_home,
        participant=metadata,
        runtime_snapshot=mounted_runtime.loading_result,
    )
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryRecallState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if outer_state is not _CurrentMemoryRecallState.READY:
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
    final_grant = _inspect_current_memory_recall_authority(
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
    if state is _CurrentMemoryRecallState.READY:
        return None
    if state is _CurrentMemoryRecallState.DENIED:
        return "authority_denied"
    return "unavailable"


def _profile_reveal_result_state(
    callback: Callable[[], str | None],
) -> str | None:
    state = _inspect_profile_revalidation(callback)
    if state is _CurrentMemoryRecallState.READY:
        return None
    if state is _CurrentMemoryRecallState.DENIED:
        return "reveal_denied"
    return "unavailable"


def _host_authored_request(text_inputs: tuple[str, ...]) -> MemoryRecallRequest:
    if type(text_inputs) is not tuple:
        raise ValueError
    return MemoryRecallRequest.from_payload(
        {
            "schema_version": MEMORY_OPERATION_SCHEMA_VERSION,
            "input": [{"type": "text", "text": text} for text in text_inputs],
        }
    )


def _query_embedding_child(
    participant: PreparedMemoryRecallParticipant,
) -> _PresealedModelEmbeddingChild | None:
    dependency = participant.selection.dependency.query_embedding
    if dependency is None:
        return None
    if type(dependency) is not MemoryQueryEmbeddingDependency:
        raise ValueError
    return _PresealedModelEmbeddingChild(
        binding=dependency.binding,
        authority_scope=dependency.authority_scope,
        purpose=MODEL_EMBED_QUERY_PURPOSE,
    )


def _pre_handler_gate(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    operation_participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
    input_owner=None,
) -> str | None:
    if type(operation_participant) is not PreparedMemoryRecallParticipant:
        return "unavailable"
    if not _same_prepared_recall_participant(operation_participant, participant):
        return "authority_denied"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
        input_owner=input_owner,
    )
    if current.state is _CurrentMemoryRecallState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryRecallState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryRecallState.DENIED:
        return "authority_denied"
    if outer_state is not _CurrentMemoryRecallState.READY:
        return "unavailable"
    final_grant = _inspect_current_memory_recall_authority(
        app_home=app_home,
        participant=current.participant,
        runtime_snapshot=mounted_runtime.loading_result,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return "authority_denied"
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _final_empty_recall_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
    input_owner=None,
) -> str | None:
    operation_scope: PluginRuntimeOperationScope | None = None
    try:
        operation_scope = mounted_runtime.open_operation_scope()
        operation_scope.ensure_active()
        current = _inspect_current_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            input_owner=input_owner,
        )
        if current.state is _CurrentMemoryRecallState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
        if outer_state is _CurrentMemoryRecallState.DENIED:
            return "authority_denied"
        if outer_state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        operation_scope.ensure_active()
        final_grant = _inspect_current_memory_recall_authority(
            app_home=app_home,
            participant=current.participant,
            runtime_snapshot=mounted_runtime.loading_result,
        )
        if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
            return "authority_denied"
        if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
            return "unavailable"
        operation_scope.ensure_active()
        return None
    except Exception:
        return "unavailable"
    finally:
        if operation_scope is not None:
            operation_scope.revoke()


def _final_reveal_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
    input_owner=None,
) -> str | None:
    reveal_scope: PluginRuntimeOperationScope | None = None
    try:
        reveal_scope = mounted_runtime.open_operation_scope()
        reveal_scope.ensure_active()
    except Exception:
        if reveal_scope is not None:
            reveal_scope.revoke()
        return "unavailable"
    try:
        current = _inspect_current_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            input_owner=input_owner,
        )
        if current.state is _CurrentMemoryRecallState.DENIED:
            return "reveal_denied"
        if current.state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
        if outer_state is _CurrentMemoryRecallState.DENIED:
            return "reveal_denied"
        if outer_state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        try:
            reveal_scope.ensure_active()
        except Exception:
            return "unavailable"
        final_grant = _inspect_current_memory_recall_authority(
            app_home=app_home,
            participant=current.participant,
            runtime_snapshot=mounted_runtime.loading_result,
        )
        if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
            return "reveal_denied"
        if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
            return "unavailable"
        try:
            reveal_scope.ensure_active()
        except Exception:
            return "unavailable"
        return None
    finally:
        reveal_scope.revoke()


def _post_intent_current_failure_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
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
        "authority_denied" if current.state is _CurrentMemoryRecallState.DENIED else "unavailable"
    )


def _provider_attempt_state(
    *,
    handler_failed: bool,
    raw_response: object,
    context_snapshot: _MemoryRecallContextSnapshot,
    database_state: _MemoryRecallDatabaseEvidenceState,
) -> str | None:
    if database_state is _MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN:
        return "outcome_unknown"
    if context_snapshot.failure_state is not None:
        return context_snapshot.failure_state
    if database_state is not _MemoryRecallDatabaseEvidenceState.READY:
        return "provider_failed" if handler_failed else "unavailable"
    if handler_failed:
        return "provider_failed"
    if (
        inspect.isawaitable(raw_response)
        or inspect.isgenerator(raw_response)
        or inspect.isasyncgen(raw_response)
    ):
        return "provider_failed"
    return None


def _validated_response(raw_response: object) -> MemoryRecallResponse:
    if type(raw_response) is MemoryRecallResponse:
        return MemoryRecallResponse.from_payload(raw_response.payload)
    return MemoryRecallResponse.from_payload(raw_response)


def _record_terminal_result(
    *,
    intent: _ProvenMemoryOperationIntent,
    state: str,
    response: MemoryRecallResponse | None = None,
) -> _MemoryRecallParticipantInvocationResult:
    outcome_state, outcome_reason, item_count = _terminal_fact(state, response=response)
    try:
        _record_memory_operation_outcome(
            intent=intent,
            outcome_state=outcome_state,
            outcome_reason=outcome_reason,
            recall_item_count=item_count,
            observe_disposition=None,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")
    return _result(state, response=response if state == "succeeded" else None)


def _terminal_fact(
    state: str,
    *,
    response: MemoryRecallResponse | None,
) -> tuple[str, str, int | None]:
    if state == "succeeded" and type(response) is MemoryRecallResponse:
        return "success", MEMORY_RECALL_SUCCEEDED_REASON, len(response.text_items)
    if response is not None:
        raise ValueError(_RECALL_UNAVAILABLE_REASON)
    if state == "authority_denied":
        return "failed", MEMORY_OPERATION_AUTHORITY_DENIED_REASON, None
    if state == "unavailable":
        return "failed", MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON, None
    if state == "provider_failed":
        return "failed", MEMORY_OPERATION_PROVIDER_FAILED_REASON, None
    if state == "response_invalid":
        return "failed", MEMORY_OPERATION_RESPONSE_INVALID_REASON, None
    if state == "reveal_denied":
        return "failed", MEMORY_RECALL_REVEAL_DENIED_REASON, None
    if state == "outcome_unknown":
        return "outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON, None
    raise ValueError(_RECALL_UNAVAILABLE_REASON)


def _freeze_database_after_gate(operation: _MemoryOperationDatabaseFacetOperation) -> None:
    try:
        operation.freeze_and_revoke()
    except Exception:
        return


def _interrupt_no_raise(
    controller: _MemoryRecallContextController | None,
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
    response: MemoryRecallResponse | None = None,
) -> _MemoryRecallParticipantInvocationResult:
    return _MemoryRecallParticipantInvocationResult(
        invocation_state=state,
        invocation_reason=_RESULT_REASONS[state],
        response=response,
    )
