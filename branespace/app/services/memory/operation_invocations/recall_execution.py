from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.invocation_events import (
    _ProvenMemoryOperationIntent,
    _record_memory_operation_intent,
    _require_caller_owned_memory_operation_intent,
)
from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
    _PreparedMemoryParticipantSnapshot,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinState,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_recall_execution_profile,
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
    _classify_memory_recall_database_snapshot,
    _open_memory_operation_database_facet,
    _prepare_memory_recall_database_facet,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _open_memory_profile_operation_database_facet,
    _prepare_memory_recall_profile_database_facet,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _close_escaped_callable_result,
    _CurrentMemoryRecallState,
    _inspect_current_participant,
    _inspect_outer_revalidation,
    _inspect_profile_revalidation,
    _MemoryRecallContextController,
    _MemoryRecallParticipantInvocationResult,
    _MemoryRecallProviderContext,
)
from branespace.app.services.memory.operation_invocations.recall_outcomes import (
    _final_empty_recall_state,
    _final_reveal_state,
    _freeze_database_after_gate,
    _host_authored_request,
    _interrupt_no_raise,
    _post_intent_current_failure_state,
    _pre_handler_gate,
    _profile_revalidation_result_state,
    _profile_reveal_result_state,
    _provider_attempt_state,
    _query_embedding_child,
    _record_terminal_result,
    _result,
    _revalidate_memory_recall_profile_lane,
    _validate_structural_inputs,
    _validated_response,
)
from branespace.app.services.memory.provider_databases.corpus_binding import recall_corpus_binding
from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OPERATION_SCHEMA_VERSION,
    MemoryRecallResponse,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

__all__: tuple[str, ...] = ()


def _invoke_memory_recall_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallParticipantInvocationResult:
    """Run one exact recall lane without exposing routing or generic invocation."""

    materialized = (
        participant if type(participant) is _MaterializedMemoryRecallParticipant else None
    )
    certified_unpinned = (
        participant if type(participant) is _CertifiedUnpinnedMemoryRecallParticipant else None
    )
    claim: _VolatileMemorySemanticInvocationClaim | None = None
    active_pin: _VolatileMemoryActiveGenerationPin | None = None
    try:
        if certified_unpinned is not None:
            claim = certified_unpinned._claim
            certified_unpinned.__post_init__()
            if certified_unpinned.operation_nonce != operation_id:
                return _result("unavailable")
            claim._claim_for_semantic_invocation()
            prepared = certified_unpinned.participant
            empty_materialized = False
        elif materialized is not None:
            claim = materialized._claim
            candidate_pin = materialized._active_pin
            if type(candidate_pin) is _VolatileMemoryActiveGenerationPin:
                active_pin = candidate_pin
            materialized.__post_init__()
            if materialized.operation_nonce != operation_id:
                return _result("unavailable")
            if type(claim) is not _VolatileMemorySemanticInvocationClaim:
                return _result("unavailable")
            claim._claim_for_semantic_invocation()
            prepared = materialized.participant
            empty_materialized = materialized.pin_state is _MemoryActiveGenerationPinState.EMPTY
            if materialized.pin_state is _MemoryActiveGenerationPinState.ACTIVE:
                if type(active_pin) is not _VolatileMemoryActiveGenerationPin:
                    return _result("unavailable")
            elif not empty_materialized or materialized._active_pin is not None:
                return _result("unavailable")
        else:
            return _result("unavailable")
        return _run_memory_recall_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=prepared,
            active_generation_pin=active_pin,
            empty_materialized=empty_materialized,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    except Exception:
        return _result("unavailable")
    finally:
        if type(active_pin) is _VolatileMemoryActiveGenerationPin:
            with suppress(BaseException):
                active_pin._revoke()
        if type(claim) is _VolatileMemorySemanticInvocationClaim:
            with suppress(BaseException):
                claim._revoke()


def _invoke_memory_recall_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody,
    participant: PreparedMemoryRecallParticipant,
    operation_id: str,
    text_inputs: tuple[str, ...],
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
    proven_intent: _ProvenMemoryOperationIntent | None = None,
    revalidate_outer_in_session=None,
) -> _MemoryRecallParticipantInvocationResult:
    """Consume one exact profile lane through its capsule-owned custody."""

    effect_taken = False
    result = _result("unavailable")
    try:
        if (
            type(prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(lane_custody) is not _MemoryRecallProfileLaneExecutionCustody
            or type(participant) is not PreparedMemoryRecallParticipant
        ):
            raise ValueError
        participant_snapshot = prepared_owner._participant_snapshot(participant)
        metadata = (
            participant if participant_snapshot is None else participant_snapshot._materialize()
        )
        _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=metadata,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
            profile_owner=prepared_owner,
        )
        admitted_lane = lane_custody._take_semantic_effect_for_profile_fanout(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            participant=participant,
            operation_nonce=operation_id,
        )
        effect_taken = True
        if (
            type(admitted_lane)
            not in (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
            or admitted_lane.participant is not participant
            or admitted_lane.operation_nonce != operation_id
        ):
            raise ValueError

        def profile_revalidation() -> str | None:
            return _revalidate_memory_recall_profile_lane(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant=participant,
                revalidate_outer_flow=revalidate_outer_flow,
                revalidate_outer_in_session=revalidate_outer_in_session,
            )

        result = _run_memory_recall_profile_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            participant=participant,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
            profile_revalidation=profile_revalidation,
            proven_intent=proven_intent,
            revalidate_outer_in_session=revalidate_outer_in_session,
        )
    except Exception:
        result = _result("unavailable")
    except BaseException:
        if effect_taken:
            with suppress(BaseException):
                lane_custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=prepared_owner,
                )
        raise

    if effect_taken:
        try:
            lane_custody._release_after_invocation(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
            )
        except Exception:
            if result.invocation_state == "outcome_unknown":
                return result
            return _result("unavailable")
    return result


def _run_memory_recall_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody,
    admitted_lane: _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant,
    participant: PreparedMemoryRecallParticipant,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
    profile_revalidation: Callable[[], str | None],
    proven_intent: _ProvenMemoryOperationIntent | None = None,
    revalidate_outer_in_session=None,
) -> _MemoryRecallParticipantInvocationResult:
    """Run one already-claimed profile Recall effect without generic rederivation."""

    try:
        if type(prepared_owner) is not _PreparedMemoryRecallProfileCoordination:
            raise ValueError
        participant_snapshot = prepared_owner._participant_snapshot(participant)
        metadata = (
            participant if participant_snapshot is None else participant_snapshot._materialize()
        )
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=metadata,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
            profile_owner=prepared_owner,
        )
        if (
            type(prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(lane_custody) is not _MemoryRecallProfileLaneExecutionCustody
            or type(admitted_lane)
            not in (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
            or admitted_lane.participant is not participant
            or admitted_lane.operation_nonce != operation_id
            or not callable(profile_revalidation)
        ):
            raise ValueError
        _resolve_memory_recall_execution_profile(participant=metadata)
        if proven_intent is not None:
            _require_caller_owned_memory_operation_intent(
                intent=proven_intent,
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                participant=participant,
                participant_snapshot=participant_snapshot,
            )
    except Exception:
        return _result("unavailable")

    # A committed caller-owned claim already admitted this inert preparation.
    # Provider entry remains fresh. The caller owns settlement and destination
    # disclosure; standalone fanout retains its own final reveal observation.
    if proven_intent is None:
        initial_state = _inspect_profile_revalidation(profile_revalidation)
        if initial_state is not _CurrentMemoryRecallState.READY:
            return _result(
                "authority_denied"
                if initial_state is _CurrentMemoryRecallState.DENIED
                else "unavailable"
            )

    materialized = (
        admitted_lane if type(admitted_lane) is _MaterializedMemoryRecallParticipant else None
    )
    active_generation_pin = (
        materialized._active_pin
        if materialized is not None
        and type(materialized._active_pin) is _VolatileMemoryActiveGenerationPin
        else None
    )
    empty_materialized = (
        materialized is not None and materialized.pin_state is _MemoryActiveGenerationPinState.EMPTY
    )
    if materialized is not None:
        if materialized.pin_state is _MemoryActiveGenerationPinState.ACTIVE:
            if type(active_generation_pin) is not _VolatileMemoryActiveGenerationPin:
                return _result("unavailable")
        elif not empty_materialized or materialized._active_pin is not None:
            return _result("unavailable")

    if empty_materialized:
        if (
            active_generation_pin is not None
            or metadata.selection.dependency.query_embedding is not None
        ):
            return _result("unavailable")
        try:
            response = MemoryRecallResponse.from_payload(
                {
                    "schema_version": MEMORY_OPERATION_SCHEMA_VERSION,
                    "items": [],
                }
            )
            intent = _profile_effect_intent(
                proven_intent=proven_intent,
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                participant=participant,
                participant_snapshot=participant_snapshot,
                runtime_snapshot=mounted_runtime.loading_result,
            )
        except TransactionOutcomeUnknownError:
            return _result("outcome_unknown")
        except Exception:
            return _result("unavailable")
        if proven_intent is None:
            final_state = _profile_revalidation_result_state(profile_revalidation)
            if final_state is not None:
                return _record_terminal_result(intent=intent, state=final_state)
        return _record_terminal_result(intent=intent, state="succeeded", response=response)

    try:
        request = _host_authored_request(text_inputs)
    except Exception:
        return _result("request_invalid")
    try:
        prepared_database = _prepare_memory_recall_profile_database_facet(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        child = _query_embedding_child(metadata)
    except Exception:
        return _result("unavailable")
    if active_generation_pin is not None and type(child) is not _PresealedModelEmbeddingChild:
        return _result("unavailable")

    try:
        intent = _profile_effect_intent(
            proven_intent=proven_intent,
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            participant=participant,
            participant_snapshot=participant_snapshot,
            runtime_snapshot=mounted_runtime.loading_result,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")

    try:
        operation = _open_memory_profile_operation_database_facet(
            prepared_database,
            corpus_binding=recall_corpus_binding(
                metadata, parent_operation_id, active_generation_pin
            ),
        )
        operation.__enter__()
    except Exception:
        return _record_terminal_result(
            intent=intent,
            state=_profile_revalidation_result_state(profile_revalidation) or "unavailable",
        )
    except BaseException:
        raise

    controller: _MemoryRecallContextController | None = None
    try:
        gate_state = _profile_revalidation_result_state(profile_revalidation)
        if gate_state is not None:
            _freeze_database_after_gate(operation)
            return _record_terminal_result(intent=intent, state=gate_state)

        controller = _MemoryRecallContextController(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=metadata,
            provider_database=operation.provider_context,
            child=child,
            active_generation_pin=active_generation_pin,
            text_inputs=request.text_inputs,
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
            profile_revalidation=profile_revalidation,
            embedding_inputs=(
                None
                if revalidate_outer_in_session is None or child is None
                else lane_custody._embedding_operation_inputs(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=prepared_owner,
                    outer_in_session=revalidate_outer_in_session,
                )
            ),
        )
        provider_context = _MemoryRecallProviderContext(
            controller=controller,
            memory_scope_id=metadata.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=parent_operation_id,
        )
        handler_failed = False
        try:
            raw_response = metadata.handler.handler(request, provider_context)
        except Exception:
            handler_failed = True
            raw_response = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        fatal = controller.fatal_base_exception
        if fatal is not None:
            _interrupt_no_raise(controller, operation)
            raise fatal

        context_snapshot = controller.freeze()
        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            database_snapshot = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_recall_database_snapshot(database_snapshot)
        state = _provider_attempt_state(
            handler_failed=handler_failed,
            raw_response=raw_response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if state is not None:
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state=state)

        try:
            response = _validated_response(raw_response)
        except Exception:
            return _record_terminal_result(intent=intent, state="response_invalid")
        if response.text_items and database_evidence.session_count == 0:
            return _record_terminal_result(intent=intent, state="response_invalid")

        if proven_intent is None:
            reveal_state = _profile_reveal_result_state(profile_revalidation)
            if reveal_state is not None:
                return _record_terminal_result(intent=intent, state=reveal_state)
        return _record_terminal_result(intent=intent, state="succeeded", response=response)
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(intent=intent, state="unavailable")
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise


def _profile_effect_intent(
    *,
    proven_intent: _ProvenMemoryOperationIntent | None,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryRecallParticipant,
    participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
    runtime_snapshot=None,
) -> _ProvenMemoryOperationIntent:
    if proven_intent is not None:
        return _require_caller_owned_memory_operation_intent(
            intent=proven_intent,
            app_home=app_home,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            participant=participant,
            participant_snapshot=participant_snapshot,
        )
    return _record_memory_operation_intent(
        app_home=app_home,
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        participant=participant,
        participant_snapshot=participant_snapshot,
        runtime_snapshot=runtime_snapshot,
    )


def _run_memory_recall_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    active_generation_pin: _VolatileMemoryActiveGenerationPin | None,
    empty_materialized: bool,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallParticipantInvocationResult:
    if type(empty_materialized) is not bool or (
        active_generation_pin is not None
        and type(active_generation_pin) is not _VolatileMemoryActiveGenerationPin
    ):
        return _result("unavailable")

    try:
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    except Exception:
        return _result("unavailable")

    from branespace.app.services.memory.operation_coordination.plans.participant_read import (
        _prepare_memory_participant_read,
    )

    try:
        input_owner = _prepare_memory_participant_read(
            home=resolved_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            participant=participant,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return _result("unavailable")

    current = _inspect_current_participant(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
        input_owner=input_owner,
    )
    if current.state is not _CurrentMemoryRecallState.READY:
        return _result(
            "authority_denied"
            if current.state is _CurrentMemoryRecallState.DENIED
            else "unavailable"
        )
    current_participant = current.participant
    if type(current_participant) is not PreparedMemoryRecallParticipant:
        return _result("unavailable")

    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is not _CurrentMemoryRecallState.READY:
        return _result(
            "authority_denied" if outer_state is _CurrentMemoryRecallState.DENIED else "unavailable"
        )

    if empty_materialized:
        if (
            active_generation_pin is not None
            or current_participant.selection.dependency.query_embedding is not None
        ):
            return _result("unavailable")
        try:
            _resolve_memory_recall_execution_profile(participant=current_participant)
            response = MemoryRecallResponse.from_payload(
                {
                    "schema_version": MEMORY_OPERATION_SCHEMA_VERSION,
                    "items": [],
                }
            )
        except Exception:
            return _result("unavailable")
        try:
            intent = _record_memory_operation_intent(
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                participant=current_participant,
                runtime_snapshot=mounted_runtime.loading_result,
            )
        except TransactionOutcomeUnknownError:
            return _result("outcome_unknown")
        except Exception:
            return _result("unavailable")
        final_state = _final_empty_recall_state(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            revalidate_outer_flow=revalidate_outer_flow,
            input_owner=input_owner,
        )
        if final_state is not None:
            return _record_terminal_result(intent=intent, state=final_state)
        return _record_terminal_result(
            intent=intent,
            state="succeeded",
            response=response,
        )

    try:
        prepared_database = _prepare_memory_recall_database_facet(
            home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            input_owner=input_owner,
        )
        _resolve_memory_recall_execution_profile(participant=current_participant)
    except Exception:
        return _result("unavailable")

    try:
        request = _host_authored_request(text_inputs)
    except Exception:
        return _result("request_invalid")
    try:
        child = _query_embedding_child(current_participant)
    except Exception:
        return _result("unavailable")
    if active_generation_pin is not None and type(child) is not _PresealedModelEmbeddingChild:
        return _result("unavailable")

    try:
        intent = _record_memory_operation_intent(
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            participant=current_participant,
            runtime_snapshot=mounted_runtime.loading_result,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")

    try:
        operation = _open_memory_operation_database_facet(
            prepared_database,
            corpus_binding=recall_corpus_binding(
                current_participant, parent_operation_id, active_generation_pin
            ),
        )
        operation.__enter__()
    except Exception:
        state = _post_intent_current_failure_state(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            input_owner=input_owner,
        )
        return _record_terminal_result(
            intent=intent,
            state=state,
        )
    except BaseException:
        raise

    controller: _MemoryRecallContextController | None = None
    try:
        provider_participant = operation.participant
        gate_state = _pre_handler_gate(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            operation_participant=provider_participant,
            revalidate_outer_flow=revalidate_outer_flow,
            input_owner=input_owner,
        )
        if gate_state is not None:
            _freeze_database_after_gate(operation)
            return _record_terminal_result(intent=intent, state=gate_state)

        controller = _MemoryRecallContextController(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            provider_database=operation.provider_context,
            child=child,
            active_generation_pin=active_generation_pin,
            text_inputs=request.text_inputs,
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
            input_owner=input_owner,
        )
        provider_context = _MemoryRecallProviderContext(
            controller=controller,
            memory_scope_id=provider_participant.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=parent_operation_id,
        )
        handler_failed = False
        try:
            raw_response = provider_participant.handler.handler(request, provider_context)
        except Exception:
            handler_failed = True
            raw_response = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        fatal = controller.fatal_base_exception
        if fatal is not None:
            _interrupt_no_raise(controller, operation)
            raise fatal

        context_snapshot = controller.freeze()
        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            database_snapshot = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_recall_database_snapshot(database_snapshot)
        state = _provider_attempt_state(
            handler_failed=handler_failed,
            raw_response=raw_response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if state is not None:
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state=state)

        try:
            response = _validated_response(raw_response)
        except Exception:
            return _record_terminal_result(intent=intent, state="response_invalid")
        if response.text_items and database_evidence.session_count == 0:
            return _record_terminal_result(intent=intent, state="response_invalid")

        reveal_state = _final_reveal_state(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            revalidate_outer_flow=revalidate_outer_flow,
            input_owner=input_owner,
        )
        if reveal_state is not None:
            return _record_terminal_result(intent=intent, state=reveal_state)
        return _record_terminal_result(
            intent=intent,
            state="succeeded",
            response=response,
        )
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(intent=intent, state="unavailable")
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise
