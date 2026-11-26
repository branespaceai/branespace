from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.invocation_events import (
    _record_memory_observe_persistence_denied_outcome,
    _record_memory_operation_intent,
    _require_caller_owned_memory_operation_intent,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MaterializedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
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
    _classify_memory_observe_database_snapshot,
    _MemoryObserveDatabaseEvidenceState,
    _open_memory_operation_database_facet,
    _prepare_memory_observe_database_facet,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.operation_invocations.observe_context import (
    _MemoryObserveContextController,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _close_escaped_callable_result,
    _CurrentMemoryObserveState,
    _inspect_current_participant,
    _inspect_outer_revalidation,
    _inspect_profile_revalidation,
    _MemoryObserveContextSnapshot,
    _MemoryObserveParticipantInvocationResult,
    _MemoryObserveProviderContext,
    _MemoryObserveStructuredProviderContext,
)
from branespace.app.services.memory.operation_invocations.observe_outcomes import (
    _document_embedding_child,
    _embedding_generation_completion_state,
    _freeze_database_after_gate,
    _interrupt_no_raise,
    _post_intent_current_failure_state,
    _pre_handler_gate,
    _profile_revalidation_result_state,
    _provider_attempt_state,
    _record_terminal_result,
    _result,
    _retention_inference_child,
    _revalidate_memory_observe_profile_lane,
    _revoke_admitted_observe_no_raise,
    _validate_structural_inputs,
    _validated_response,
)
from branespace.app.services.memory.provider_databases.corpus_binding import observe_corpus_binding
from branespace.kernel.domain.models.model_inference import MODEL_INFER_STRUCTURED_CONTRACT_ID
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .initial_generation import InitialMemoryPreparation

__all__: tuple[str, ...] = ()


def _invoke_memory_observe_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Run one exact observe lane without exposing routing or private storage."""

    materialized = (
        participant if type(participant) is _MaterializedMemoryObserveParticipant else None
    )
    certified_unpinned = (
        participant if type(participant) is _CertifiedUnpinnedMemoryObserveParticipant else None
    )
    exact_participant: PreparedMemoryObserveParticipant | None = None
    try:
        if certified_unpinned is not None:
            certified_unpinned.__post_init__()
            if certified_unpinned.operation_nonce != operation_id:
                return _result("unavailable")
            certified_unpinned._claim._claim_for_semantic_invocation()
            exact_participant = certified_unpinned.participant
        elif materialized is not None:
            materialized.__post_init__()
            if materialized.operation_nonce != operation_id:
                return _result("unavailable")
            materialized._claim._claim_for_semantic_invocation()
            exact_participant = materialized.participant
        else:
            return _result("unavailable")
        return _run_memory_observe_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=exact_participant,
            materialized=materialized,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    except Exception:
        return _result("unavailable")
    finally:
        _revoke_admitted_observe_no_raise(
            materialized if materialized is not None else certified_unpinned
        )


def _invoke_memory_observe_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    participant: PreparedMemoryObserveParticipant,
    operation_id: str,
    envelope: _SealedMemoryObserveEnvelope,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
    proven_intent=None,
) -> _MemoryObserveParticipantInvocationResult:
    """Consume one exact profile Observe lane through its capsule custody."""

    invocation_taken = False
    result = _result("unavailable")
    try:
        if (
            type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            or type(participant) is not PreparedMemoryObserveParticipant
        ):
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
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
            profile_owner=prepared_owner,
        )
        execution_profile = _resolve_memory_observe_execution_profile(
            participant=metadata,
        )

        if not execution_profile.persistence_admitted:
            lane_custody._take_persistence_denied_outcome_for_profile_fanout(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                participant=participant,
                operation_nonce=operation_id,
            )
            invocation_taken = True
            lane_custody._revalidate_claimed_persistence_denied_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            )
            try:
                _record_memory_observe_persistence_denied_outcome(
                    app_home=resolved_home,
                    operation_id=operation_id,
                    parent_operation_id=envelope.causal_exclusion_id,
                    participant=participant,
                    participant_snapshot=participant_snapshot,
                    runtime_snapshot=mounted_runtime.loading_result,
                )
            except TransactionOutcomeUnknownError:
                result = _result("outcome_unknown")
            except Exception:
                result = _result("unavailable")
            else:
                result = _result("persistence_denied")
        else:
            admitted_lane = lane_custody._take_semantic_effect_for_profile_fanout(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                participant=participant,
                operation_nonce=operation_id,
            )
            invocation_taken = True
            if (
                type(admitted_lane)
                not in (
                    _MaterializedMemoryObserveParticipant,
                    _CertifiedUnpinnedMemoryObserveParticipant,
                )
                or admitted_lane.participant is not participant
                or admitted_lane.operation_nonce != operation_id
            ):
                raise ValueError

            def profile_revalidation() -> str | None:
                return _revalidate_memory_observe_profile_lane(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=prepared_owner,
                    lane_custody=lane_custody,
                    participant=participant,
                    revalidate_outer_flow=revalidate_outer_flow,
                )

            result = _run_memory_observe_profile_participant(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
                participant=participant,
                envelope=envelope,
                operation_id=operation_id,
                command_origin=command_origin,
                vault=vault,
                revalidate_outer_flow=revalidate_outer_flow,
                profile_revalidation=profile_revalidation,
                proven_intent=proven_intent,
            )
    except Exception:
        result = _result("unavailable")
    except BaseException:
        if invocation_taken:
            with suppress(BaseException):
                lane_custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=prepared_owner,
                )
        raise

    if invocation_taken:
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


def _run_memory_observe_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    admitted_lane: _MaterializedMemoryObserveParticipant
    | _CertifiedUnpinnedMemoryObserveParticipant,
    participant: PreparedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
    profile_revalidation: Callable[[], str | None],
    proven_intent=None,
) -> _MemoryObserveParticipantInvocationResult:
    """Run one claimed profile Observe effect without generic rederivation."""

    try:
        if type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination:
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
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
            profile_owner=prepared_owner,
        )
        if (
            type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            or type(admitted_lane)
            not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            or admitted_lane.participant is not participant
            or admitted_lane.operation_nonce != operation_id
            or not callable(profile_revalidation)
            or not _resolve_memory_observe_execution_profile(
                participant=metadata
            ).persistence_admitted
        ):
            raise ValueError
    except Exception:
        return _result("unavailable")

    if proven_intent is not None:
        try:
            intent = _require_caller_owned_memory_operation_intent(
                intent=proven_intent,
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=envelope.causal_exclusion_id,
                participant=participant,
                participant_snapshot=participant_snapshot,
            )
        except Exception:
            return _result("unavailable")

    # Inert handle construction consumes the acknowledged claim. Standalone
    # callers retain their pre-write check; every provider entry remains fresh.
    if proven_intent is None:
        initial_state = _inspect_profile_revalidation(profile_revalidation)
        if initial_state is not _CurrentMemoryObserveState.READY:
            state = (
                "authority_denied"
                if initial_state is _CurrentMemoryObserveState.DENIED
                else "unavailable"
            )
            return _result(state)

    materialized = (
        admitted_lane if type(admitted_lane) is _MaterializedMemoryObserveParticipant else None
    )
    try:
        prepared_database = _prepare_memory_observe_profile_database_facet(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        retention_inference_child = _retention_inference_child(
            metadata,
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        )
        document_embedding_child = _document_embedding_child(metadata)
    except Exception:
        return (
            _result("unavailable")
            if proven_intent is None
            else _record_terminal_result(intent=intent, state="unavailable")
        )

    try:
        intent = (
            intent
            if proven_intent is not None
            else _record_memory_operation_intent(
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=envelope.causal_exclusion_id,
                participant=participant,
                participant_snapshot=participant_snapshot,
                runtime_snapshot=mounted_runtime.loading_result,
            )
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")

    try:
        operation = _open_memory_profile_operation_database_facet(
            prepared_database,
            corpus_binding=observe_corpus_binding(
                metadata, envelope, materialized._active_pin if materialized else None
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

    controller: _MemoryObserveContextController | None = None
    handler_entered = False
    try:
        gate_state = _profile_revalidation_result_state(profile_revalidation)
        if gate_state is not None:
            _freeze_database_after_gate(operation)
            return _record_terminal_result(intent=intent, state=gate_state)

        controller = _MemoryObserveContextController(
            initial_preparation=InitialMemoryPreparation(
                mounted_runtime=mounted_runtime,
                participant=metadata,
                envelope=envelope,
                intent=intent,
            ),
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=metadata,
            database_operation=operation,
            provider_database=operation.provider_context,
            retention_inference_child=retention_inference_child,
            document_embedding_child=document_embedding_child,
            embedding_generation_pin_state=(
                materialized.pin_state if materialized is not None else None
            ),
            active_generation_pin=(materialized._active_pin if materialized is not None else None),
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
            profile_revalidation=profile_revalidation,
        )
        context_type = (
            _MemoryObserveStructuredProviderContext
            if retention_inference_child is not None
            and retention_inference_child.provider_contract.contract_id
            == MODEL_INFER_STRUCTURED_CONTRACT_ID
            else _MemoryObserveProviderContext
        )
        provider_context = context_type(
            controller=controller,
            memory_scope_id=metadata.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=envelope.causal_exclusion_id,
            observation_id=envelope.observation_id,
            operation_binding_digest=metadata.binding.digest,
        )
        handler_failed = False
        handler_entered = True
        try:
            raw_response = metadata.handler.handler(envelope.request, provider_context)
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

        try:
            context_snapshot = controller.freeze()
        except Exception:
            context_snapshot = _MemoryObserveContextSnapshot(
                failure_state="provider_failed",
                retention_inference_attempt_count=0,
                document_embedding_attempt_count=0,
                embedding_generation_state=(
                    materialized.pin_state.value if materialized is not None else None
                ),
                document_embedding_succeeded=False,
                generation_confirmed_after_embedding=False,
            )
            with suppress(BaseException):
                controller.interrupt()
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            _interrupt_no_raise(controller, operation)
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state="outcome_unknown")
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_observe_database_snapshot(database_snapshot)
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
            return _record_terminal_result(
                intent=intent,
                state=(
                    "outcome_unknown"
                    if database_evidence.state is _MemoryObserveDatabaseEvidenceState.READY
                    else "response_invalid"
                ),
            )
        generation_state = _embedding_generation_completion_state(
            response=response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if generation_state is not None:
            return _record_terminal_result(intent=intent, state=generation_state)
        if database_evidence.state is not _MemoryObserveDatabaseEvidenceState.READY:
            return _record_terminal_result(intent=intent, state="response_invalid")
        return _record_terminal_result(intent=intent, state="succeeded", response=response)
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(
            intent=intent,
            state="outcome_unknown" if handler_entered else "unavailable",
        )
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise


def _run_memory_observe_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    materialized: _MaterializedMemoryObserveParticipant | None,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Execute one claimed materialized lane or the retained legacy proof lane."""

    try:
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        execution_profile = _resolve_memory_observe_execution_profile(
            participant=participant,
        )
    except Exception:
        return _result("unavailable")

    if not execution_profile.persistence_admitted:
        try:
            _record_memory_observe_persistence_denied_outcome(
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=envelope.causal_exclusion_id,
                participant=participant,
                runtime_snapshot=mounted_runtime.loading_result,
            )
        except TransactionOutcomeUnknownError:
            return _result("outcome_unknown")
        except Exception:
            return _result("unavailable")
        return _result("persistence_denied")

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
    if current.state is not _CurrentMemoryObserveState.READY:
        return _result(
            "authority_denied"
            if current.state is _CurrentMemoryObserveState.DENIED
            else "unavailable"
        )
    current_participant = current.participant
    if type(current_participant) is not PreparedMemoryObserveParticipant:
        return _result("unavailable")

    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is not _CurrentMemoryObserveState.READY:
        return _result(
            "authority_denied"
            if outer_state is _CurrentMemoryObserveState.DENIED
            else "unavailable"
        )

    try:
        prepared_database = _prepare_memory_observe_database_facet(
            home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            input_owner=input_owner,
        )
        _resolve_memory_observe_execution_profile(participant=current_participant)
    except Exception:
        return _result("unavailable")

    request = envelope.request
    try:
        retention_inference_child = _retention_inference_child(
            current_participant,
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        )
        document_embedding_child = _document_embedding_child(current_participant)
    except Exception:
        return _result("unavailable")

    try:
        intent = _record_memory_operation_intent(
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=envelope.causal_exclusion_id,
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
            corpus_binding=observe_corpus_binding(
                current_participant, envelope, materialized._active_pin if materialized else None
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
        return _record_terminal_result(intent=intent, state=state)
    except BaseException:
        raise

    controller: _MemoryObserveContextController | None = None
    handler_entered = False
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

        controller = _MemoryObserveContextController(
            initial_preparation=InitialMemoryPreparation(
                mounted_runtime=mounted_runtime,
                participant=provider_participant,
                envelope=envelope,
                intent=intent,
            ),
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            database_operation=operation,
            provider_database=operation.provider_context,
            retention_inference_child=retention_inference_child,
            document_embedding_child=document_embedding_child,
            embedding_generation_pin_state=(
                materialized.pin_state if materialized is not None else None
            ),
            active_generation_pin=(materialized._active_pin if materialized is not None else None),
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
            input_owner=input_owner,
        )
        context_type = (
            _MemoryObserveStructuredProviderContext
            if retention_inference_child is not None
            and retention_inference_child.provider_contract.contract_id
            == MODEL_INFER_STRUCTURED_CONTRACT_ID
            else _MemoryObserveProviderContext
        )
        provider_context = context_type(
            controller=controller,
            memory_scope_id=provider_participant.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=envelope.causal_exclusion_id,
            observation_id=envelope.observation_id,
            operation_binding_digest=provider_participant.binding.digest,
        )
        handler_failed = False
        handler_entered = True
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

        try:
            context_snapshot = controller.freeze()
        except Exception:
            context_snapshot = _MemoryObserveContextSnapshot(
                failure_state="provider_failed",
                retention_inference_attempt_count=0,
                document_embedding_attempt_count=0,
                embedding_generation_state=(
                    materialized.pin_state.value if materialized is not None else None
                ),
                document_embedding_succeeded=False,
                generation_confirmed_after_embedding=False,
            )
            with suppress(BaseException):
                controller.interrupt()
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            _interrupt_no_raise(controller, operation)
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state="outcome_unknown")
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_observe_database_snapshot(database_snapshot)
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
            return _record_terminal_result(
                intent=intent,
                state=(
                    "outcome_unknown"
                    if database_evidence.state is _MemoryObserveDatabaseEvidenceState.READY
                    else "response_invalid"
                ),
            )
        generation_state = _embedding_generation_completion_state(
            response=response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if generation_state is not None:
            return _record_terminal_result(intent=intent, state=generation_state)
        if database_evidence.state is not _MemoryObserveDatabaseEvidenceState.READY:
            return _record_terminal_result(intent=intent, state="response_invalid")
        return _record_terminal_result(
            intent=intent,
            state="succeeded",
            response=response,
        )
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(
            intent=intent,
            state="outcome_unknown" if handler_entered else "unavailable",
        )
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise
