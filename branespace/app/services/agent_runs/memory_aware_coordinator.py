from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import Any
from uuid import UUID

from branespace.app.services.agent_runs.commands import (
    ADMISSION_DENIED_REASON,
    LIFECYCLE_INVALID_REASON,
    NOT_ROUTED_REASON,
    OUTCOME_UNKNOWN_REASON,
    TERMINALIZATION_UNAVAILABLE_REASON,
    _write_memory_aware_failure_terminal,
    _write_memory_aware_success_terminal,
    lifecycle_identity,
    read_agent_run_facts,
)
from branespace.app.services.agent_runs.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agent_runs.lifecycle import AgentRunLifecycle
from branespace.app.services.agent_runs.memory_aware_context import (
    _AgentRunMemoryAwareControllerSnapshot,
    _AgentRunMemoryAwareHostModelAttemptResult,
    _AgentRunMemoryAwareModelAttemptEvidence,
    _AgentRunMemoryRecallHostItem,
    _AgentRunMemoryRecallHostResult,
    _AgentRunMemoryRecallHostSlot,
    _AgentRunMemorySelectionEvidence,
)
from branespace.app.services.agent_runs.memory_aware_selection import (
    _AgentRunMemorySelectionWriteResult,
    _write_agent_run_memory_selection,
)
from branespace.app.services.agent_runs.model_child import (
    execute_strict_model_child,
    incomplete_attempt,
)
from branespace.app.services.capability_invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.capability_invocation_preflights.dtos import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.capability_invocations import (
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.memory_operations.fanout import (
    _invoke_memory_observe_profile_plan,
    _invoke_memory_recall_profile_plan,
    _MemoryRecallAttributedItem,
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from branespace.app.services.memory_operations.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.model_inference.commands import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.kernel.domain.agent_runs import (
    AgentRunContractValidationError,
    AgentRunInitiator,
    AgentRunProviderResult,
    AgentRunRequest,
    AgentRunResponse,
    build_agent_run_bound_model_inference_request,
    classify_agent_run_handler_outcome,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    agent_run_memory_aware_model_inference_intent_payload,
    select_agent_run_memory_aware_failure_reason,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.services.agent_runs import agent_run_initialized_prefix_matches

__all__: tuple[str, ...] = ()

_MEMORY_AWARE_COORDINATOR_GUARD = object()
_COORDINATOR_UNAVAILABLE_REASON = "Memory-aware agent coordination unavailable."
_COORDINATION_STATES = frozenset(
    (
        "succeeded",
        "failed",
        "unavailable",
        "not_routed",
        "admission_denied",
        "outcome_unknown",
    )
)
_RECALL_FAILURE_REASONS = {
    "failed": "memory_recall_failed",
    "authority_denied": "memory_recall_authority_denied",
    "unavailable": "memory_recall_unavailable",
}


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareCoordinationResult:
    app_home: Path
    invocation_state: str
    invocation_reason: str
    agent_run_invocation_id: str
    job_id: str | None = None
    run_id: str | None = None
    move_id: str | None = None
    child_model_invocation_id: str | None = None
    response_envelope: AgentRunResponse | None = field(default=None, repr=False)
    trace_event_id: str | None = None
    trace_event_sequence: int | None = None

    def __post_init__(self) -> None:
        lifecycle_ids = (self.job_id, self.run_id, self.move_id)
        if (
            not isinstance(self.app_home, Path)
            or self.invocation_state not in _COORDINATION_STATES
            or type(self.invocation_reason) is not str
            or not self.invocation_reason
            or not _is_canonical_uuid(self.agent_run_invocation_id)
            or any(value is not None and not _is_canonical_uuid(value) for value in lifecycle_ids)
            or (
                any(value is None for value in lifecycle_ids)
                and any(value is not None for value in lifecycle_ids)
            )
            or (
                self.child_model_invocation_id is not None
                and not _is_canonical_uuid(self.child_model_invocation_id)
            )
            or (self.invocation_state == "succeeded")
            is not (type(self.response_envelope) is AgentRunResponse)
            or (self.trace_event_id is None) is not (self.trace_event_sequence is None)
            or (
                self.trace_event_id is not None
                and (
                    not _is_canonical_uuid(self.trace_event_id)
                    or type(self.trace_event_sequence) is not int
                    or self.trace_event_sequence < 1
                )
            )
        ):
            raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)


class _AgentRunMemoryAwareHostCallbacks:
    """One guarded callback pair owned by one exact execution owner."""

    __slots__ = (
        "__execution_owner",
        "__lock",
        "__model_callback",
        "__owner_thread_id",
        "__recall_callback",
        "__state",
    )

    def __init__(
        self,
        *,
        execution_owner: object,
        recall_callback: Callable[[], _AgentRunMemoryRecallHostResult],
        model_callback: Callable[
            [dict[str, Any], _AgentRunMemorySelectionEvidence],
            _AgentRunMemoryAwareHostModelAttemptResult,
        ],
    ) -> None:
        if not callable(recall_callback) or not callable(model_callback):
            raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
        self.__execution_owner = execution_owner
        self.__lock = RLock()
        self.__model_callback = model_callback
        self.__owner_thread_id = get_ident()
        self.__recall_callback = recall_callback
        self.__state = "ready"

    def _claim_for_execution_owner(
        self,
        *,
        _guard: object,
        execution_owner: object,
    ) -> tuple[
        Callable[[], _AgentRunMemoryRecallHostResult],
        Callable[
            [dict[str, Any], _AgentRunMemorySelectionEvidence],
            _AgentRunMemoryAwareHostModelAttemptResult,
        ],
    ]:
        with self.__lock:
            if (
                _guard is not _MEMORY_AWARE_COORDINATOR_GUARD
                or self.__state != "ready"
                or get_ident() != self.__owner_thread_id
                or execution_owner is not self.__execution_owner
            ):
                raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
            self.__state = "claimed"
            return self.__recall_callback, self.__model_callback

    def __repr__(self) -> str:
        return "<Memory-aware agent host callbacks>"


class _ExpectedHostCallbackStop(RuntimeError):
    """Private ordinary control flow converted into a poisoned provider context."""


class _HostEffectCapture:
    __slots__ = (
        "model_attempt",
        "pre_model_failure",
        "recall_protocol_invalid",
        "recall_state",
        "selection_event",
        "selection_state",
    )

    def __init__(self) -> None:
        self.model_attempt: AgentRunBoundModelAttemptResult | None = None
        self.pre_model_failure: str | None = None
        self.recall_protocol_invalid = False
        self.recall_state: str | None = None
        self.selection_event: Event | None = None
        self.selection_state: str | None = None


def _coordinate_agent_run_memory_aware_execution(
    *,
    prepared_execution: object,
    request: AgentRunRequest,
    agent_run_invocation_id: str,
    vault: SecretVault | None,
) -> _AgentRunMemoryAwareCoordinationResult:
    """Consume one fully admitted owner through the exact Memory-aware profile."""

    from branespace.app.services.agent_runs.memory_aware_execution import (
        _PreparedAgentRunMemoryAwareExecution,
    )

    if type(prepared_execution) is not _PreparedAgentRunMemoryAwareExecution:
        raise TypeError(_COORDINATOR_UNAVAILABLE_REASON)
    return prepared_execution._coordinate(
        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        request=request,
        agent_run_invocation_id=agent_run_invocation_id,
        vault=vault,
    )


def _coordinate_owned_agent_run_memory_aware_execution(
    *,
    _guard: object,
    execution_owner: object,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall: _PreparedMemoryRecallProfileCoordination,
    observe: _PreparedMemoryObserveProfileCoordination,
    request: AgentRunRequest,
    agent_run_invocation_id: str,
    vault: SecretVault | None,
) -> _AgentRunMemoryAwareCoordinationResult:
    from branespace.app.services.agent_runs.memory_aware_execution import (
        _AgentRunMemoryAwareExecutionAuthorityDenied,
        _AgentRunMemoryAwareExecutionUnavailable,
        _PreparedAgentRunMemoryAwareExecution,
    )

    if (
        _guard is not _MEMORY_AWARE_COORDINATOR_GUARD
        or type(execution_owner) is not _PreparedAgentRunMemoryAwareExecution
        or not isinstance(app_home, Path)
        or type(source_roots) is not tuple
        or not source_roots
        or any(not isinstance(root, Path) for root in source_roots)
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(initiator) is not AgentRunInitiator
        or type(binding) is not AgentRunMemoryAwareBinding
        or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        or type(recall) is not _PreparedMemoryRecallProfileCoordination
        or type(observe) is not _PreparedMemoryObserveProfileCoordination
        or type(request) is not AgentRunRequest
        or not _is_canonical_uuid(agent_run_invocation_id)
    ):
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)

    try:
        original_text_inputs = request.text_goals
        observe_envelope = _seal_memory_observe_envelope(
            text_inputs=original_text_inputs,
            causal_exclusion_id=agent_run_invocation_id,
        )
    except Exception:
        return _result(
            app_home=app_home,
            state="unavailable",
            reason=_COORDINATOR_UNAVAILABLE_REASON,
            invocation_id=agent_run_invocation_id,
        )

    try:
        initialized = execution_owner._initialize_lifecycle(
            agent_run_invocation_id=agent_run_invocation_id,
        )
    except _AgentRunMemoryAwareExecutionAuthorityDenied:
        return _result(
            app_home=app_home,
            state="admission_denied",
            reason=ADMISSION_DENIED_REASON,
            invocation_id=agent_run_invocation_id,
        )
    except _AgentRunMemoryAwareExecutionUnavailable:
        return _result(
            app_home=app_home,
            state="not_routed",
            reason=NOT_ROUTED_REASON,
            invocation_id=agent_run_invocation_id,
        )
    lifecycle = initialized.lifecycle
    if initialized.state != "initialized" or type(lifecycle) is not AgentRunLifecycle:
        return _result(
            app_home=app_home,
            state=("outcome_unknown" if initialized.state == "outcome_unknown" else "unavailable"),
            reason=(
                OUTCOME_UNKNOWN_REASON
                if initialized.state == "outcome_unknown"
                else initialized.reason
            ),
            invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
        )

    if not _initialized_prefix_is_exact(
        app_home=app_home,
        lifecycle=lifecycle,
        invocation_id=agent_run_invocation_id,
    ):
        execution_owner._finish_handler_without_invocation(
            _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        )
        return _close_failure_then_observe(
            execution_owner=execution_owner,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            observe=observe,
            observe_envelope=observe_envelope,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            failure_reason=LIFECYCLE_INVALID_REASON,
            attempt=None,
            vault=vault,
        )

    pre_handler_state = execution_owner._inspect_live_handler_flow(
        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
    )
    if pre_handler_state is not None:
        execution_owner._finish_handler_without_invocation(
            _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        )
        return _close_failure_then_observe(
            execution_owner=execution_owner,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            observe=observe,
            observe_envelope=observe_envelope,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            failure_reason=(
                "agent_authority_denied"
                if pre_handler_state == "authority_denied"
                else "memory_aware_context_invalid"
            ),
            attempt=None,
            vault=vault,
        )

    capture = _HostEffectCapture()

    def live_handler_gate() -> str | None:
        return execution_owner._inspect_live_handler_flow(
            _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        )

    def host_recall() -> _AgentRunMemoryRecallHostResult:
        initial_state = live_handler_gate()
        if initial_state is not None:
            host_result = _empty_recall_host_result(initial_state)
        else:
            try:
                raw_result = _invoke_memory_recall_profile_plan(
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=recall,
                    text_inputs=original_text_inputs,
                    parent_operation_id=agent_run_invocation_id,
                    command_origin=initiator.command_origin,
                    vault=vault,
                    revalidate_outer_flow=live_handler_gate,
                )
            except Exception:
                host_result = _empty_recall_host_result("unavailable")
            else:
                try:
                    host_result = _adapt_recall_result(raw_result, binding=binding)
                except Exception:
                    capture.recall_protocol_invalid = True
                    host_result = _empty_recall_host_result("unavailable")
        capture.recall_state = host_result.fanout_state
        return host_result

    def host_model(
        payload: dict[str, Any],
        evidence: _AgentRunMemorySelectionEvidence,
    ) -> _AgentRunMemoryAwareHostModelAttemptResult:
        flow_state = live_handler_gate()
        if flow_state is not None:
            capture.pre_model_failure = (
                "agent_authority_denied"
                if flow_state == "authority_denied"
                else "memory_aware_context_invalid"
            )
            raise _ExpectedHostCallbackStop(_COORDINATOR_UNAVAILABLE_REASON)

        selection = _write_agent_run_memory_selection(
            app_home=app_home,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            binding=binding,
            authority_scope=authority_scope,
            evidence=evidence,
        )
        if type(selection) is not _AgentRunMemorySelectionWriteResult:
            raise _ExpectedHostCallbackStop(_COORDINATOR_UNAVAILABLE_REASON)
        capture.selection_state = selection.state
        capture.selection_event = selection.selection_event
        if selection.state != "confirmed":
            raise _ExpectedHostCallbackStop(_COORDINATOR_UNAVAILABLE_REASON)
        assert selection.selection_event is not None

        attempt = _invoke_bound_model_after_selection(
            execution_owner=execution_owner,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            selection_event=selection.selection_event,
            payload=payload,
            vault=vault,
        )
        capture.model_attempt = attempt
        return _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(attempt)

    callbacks = _AgentRunMemoryAwareHostCallbacks(
        execution_owner=execution_owner,
        recall_callback=host_recall,
        model_callback=host_model,
    )
    handler_attempt = execution_owner._invoke_agent_handler(
        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        request=request,
        callbacks=callbacks,
    )
    outcome, provider_result = _classify_handler_attempt(handler_attempt, capture=capture)
    if outcome == "outcome_unknown":
        return _result(
            app_home=app_home,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            attempt=capture.model_attempt,
        )
    if outcome != "succeeded":
        return _close_failure_then_observe(
            execution_owner=execution_owner,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            observe=observe,
            observe_envelope=observe_envelope,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            failure_reason=outcome,
            attempt=capture.model_attempt,
            vault=vault,
        )

    if provider_result is None or capture.model_attempt is None:
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
    terminal = _write_memory_aware_success_terminal(
        app_home=app_home,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=capture.model_attempt,
    )
    if terminal.state == "failed":
        return _close_failure_then_observe(
            execution_owner=execution_owner,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            observe=observe,
            observe_envelope=observe_envelope,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            failure_reason=terminal.reason,
            attempt=capture.model_attempt,
            vault=vault,
        )
    if terminal.state != "succeeded":
        return _nonterminal_result(
            app_home=app_home,
            lifecycle=lifecycle,
            invocation_id=agent_run_invocation_id,
            attempt=capture.model_attempt,
            terminal_state=terminal.state,
        )

    response = AgentRunResponse.from_result(
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        provider_result=provider_result,
    )
    result = _result(
        app_home=app_home,
        state="succeeded",
        reason="agent run completed.",
        invocation_id=agent_run_invocation_id,
        lifecycle=lifecycle,
        attempt=capture.model_attempt,
        response=response,
        trace_event=terminal.trace_event,
    )
    _observe_known_terminal(
        execution_owner=execution_owner,
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        observe=observe,
        envelope=observe_envelope,
        initiator=initiator,
        lifecycle=lifecycle,
        invocation_id=agent_run_invocation_id,
        expected_state="completed",
        expected_failure_reason=None,
        vault=vault,
    )
    return result


def _invoke_bound_model_after_selection(
    *,
    execution_owner: object,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
    selection_event: Event,
    payload: dict[str, Any],
    vault: SecretVault | None,
) -> AgentRunBoundModelAttemptResult:
    try:
        request = build_agent_run_bound_model_inference_request(
            payload,
            selected_model_id=binding.payload["selected_model_id"],
        )
    except AgentRunContractValidationError:
        return incomplete_attempt("request_invalid")

    state = execution_owner._inspect_live_handler_flow(
        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
    )
    if state is not None:
        return incomplete_attempt(
            "authority_denied" if state == "authority_denied" else "unavailable"
        )
    model_provider = binding.payload["model_provider"]
    agent_provider = binding.payload["agent_provider"]
    try:
        child = prepare_model_inference_provider_invocation(
            home=app_home,
            caller_plugin_id=agent_provider["provider_plugin_id"],
            command_origin=initiator.command_origin,
            payload=request.payload,
            provider_id=model_provider["provider_id"],
            plugin_source_roots=source_roots,
            vault=vault,
            runtime_loading_result=mounted_runtime.loading_result,
        )
    except Exception:
        return incomplete_attempt("unavailable")
    if (
        type(child) is not PreparedCapabilityProviderInvocation
        or type(child.preparation) is not CapabilityInvocationEnvelopePreparationResult
    ):
        return incomplete_attempt("unavailable")
    child_state = child.preparation.preparation_state
    if child_state != "ready":
        return incomplete_attempt(
            "request_invalid"
            if child_state == "payload_invalid"
            else ("authority_denied" if child_state == "admission_denied" else "unavailable")
        )
    if not _prepared_model_child_matches_binding(
        child,
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        command_origin=initiator.command_origin,
        agent_provider=agent_provider,
        model_provider=model_provider,
        expected_payload=request.payload,
        expected_model_id=binding.payload["selected_model_id"],
    ):
        return incomplete_attempt("unavailable")

    def intent_payload(child_invocation_id: str) -> Mapping[str, Any]:
        return agent_run_memory_aware_model_inference_intent_payload(
            agent_run_invocation_id=invocation_id,
            child_model_invocation_id=child_invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            memory_selection_event_id=selection_event.id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        )

    def revalidate_before_provider() -> str | None:
        return execution_owner._inspect_live_handler_flow(
            _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
        )

    return execute_strict_model_child(
        prepared=child,
        intent_actor_id=agent_provider["provider_plugin_id"],
        intent_payload_factory=intent_payload,
        pre_provider_revalidation=revalidate_before_provider,
    )


def _prepared_model_child_matches_binding(
    child: PreparedCapabilityProviderInvocation,
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    command_origin: str,
    agent_provider: Mapping[str, Any],
    model_provider: Mapping[str, Any],
    expected_payload: Mapping[str, Any],
    expected_model_id: str,
) -> bool:
    preparation = child.preparation
    envelope = child.request_envelope
    preflight = preparation.preflight
    expected_model = expected_payload.get("model")
    envelope_model = getattr(envelope, "payload", {}).get("model")
    try:
        current_loading_result = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
    except Exception:
        return False
    return (
        type(preparation) is CapabilityInvocationEnvelopePreparationResult
        and type(preflight) is CapabilityInvocationPreflightInspectionResult
        and type(envelope) is CapabilityInvocationRequestEnvelope
        and preparation.request_envelope is envelope
        and preparation.app_home == app_home
        and preparation.command_origin == command_origin
        and preparation.caller_plugin_id == agent_provider["provider_plugin_id"]
        and preparation.capability_name == MODEL_INFER_CAPABILITY_NAME
        and preparation.requested_provider_id == model_provider["provider_id"]
        and preflight.runtime_loading_result is current_loading_result
        and child.runtime_loading_result is current_loading_result
        and current_loading_result is mounted_runtime.loading_result
        and child.plugin_source_roots == source_roots
        and envelope.command_origin == command_origin
        and envelope.caller_plugin_id == agent_provider["provider_plugin_id"]
        and envelope.capability_name == MODEL_INFER_CAPABILITY_NAME
        and envelope.requested_provider_id == model_provider["provider_id"]
        and envelope.selected_provider_id == model_provider["provider_id"]
        and envelope.selected_provider_plugin_id == model_provider["provider_plugin_id"]
        and envelope.selected_capability_name == MODEL_INFER_CAPABILITY_NAME
        and envelope.payload == expected_payload
        and expected_payload.get("metadata") == {}
        and envelope.payload.get("metadata") == {}
        and isinstance(expected_model, Mapping)
        and set(expected_model) == {"requested_model_id"}
        and expected_model.get("requested_model_id") == expected_model_id
        and isinstance(envelope_model, Mapping)
        and set(envelope_model) == {"requested_model_id"}
        and envelope_model.get("requested_model_id") == expected_model_id
    )


def _classify_handler_attempt(
    handler_attempt: object,
    *,
    capture: _HostEffectCapture,
) -> tuple[str, AgentRunProviderResult | None]:
    from branespace.app.services.agent_runs.memory_aware_execution import (
        _AgentRunMemoryAwareHandlerAttempt,
    )

    if type(handler_attempt) is not _AgentRunMemoryAwareHandlerAttempt:
        return "memory_aware_context_invalid", None
    snapshot = handler_attempt.snapshot
    if type(snapshot) is not _AgentRunMemoryAwareControllerSnapshot:
        return "memory_aware_context_invalid", None

    attempt_state = (
        None
        if type(capture.model_attempt) is not AgentRunBoundModelAttemptResult
        else capture.model_attempt.attempt_state
    )
    if (
        (
            capture.recall_state == "outcome_unknown"
            and snapshot.recall_fanout_state == "outcome_unknown"
        )
        or capture.selection_state == "outcome_unknown"
        or attempt_state == "outcome_unknown"
    ):
        return "outcome_unknown", None
    if not _snapshot_is_coherent(snapshot, capture=capture):
        return "memory_aware_context_invalid", None
    if capture.recall_protocol_invalid:
        return "memory_aware_context_invalid", None

    recall_failure = _exact_recall_failure(snapshot, capture=capture)
    selection_stop = _exact_selection_stop(snapshot, capture=capture)
    pre_model_stop = _exact_pre_model_stop(snapshot, capture=capture)
    if snapshot.poisoned and not (recall_failure or selection_stop or pre_model_stop):
        return "memory_aware_context_invalid", None
    if recall_failure:
        assert capture.recall_state is not None
        return _validated_failure_reason(_RECALL_FAILURE_REASONS[capture.recall_state]), None
    if selection_stop:
        return _validated_failure_reason("memory_selection_unavailable"), None
    if pre_model_stop:
        assert capture.pre_model_failure is not None
        return _validated_failure_reason(capture.pre_model_failure), None

    provider_result: AgentRunProviderResult | None = None
    if not handler_attempt.provider_failed:
        try:
            provider_result = AgentRunProviderResult.from_payload(handler_attempt.provider_return)
        except Exception:
            provider_result = None
    try:
        ordinary = classify_agent_run_handler_outcome(
            cardinality_violated=False,
            attempt_state=attempt_state,
            provider_failed=handler_attempt.provider_failed,
            provider_result_valid=provider_result is not None,
        )
    except AgentRunContractValidationError:
        return "memory_aware_context_invalid", None
    if ordinary.state == "outcome_unknown":
        return "outcome_unknown", None
    if ordinary.failure_reason is not None:
        return _validated_failure_reason(ordinary.failure_reason), None
    return "succeeded", provider_result


def _snapshot_is_coherent(
    snapshot: object,
    *,
    capture: _HostEffectCapture,
) -> bool:
    if type(snapshot) is not _AgentRunMemoryAwareControllerSnapshot:
        return False
    count_fields = (
        snapshot.base_block_registration_attempt_count,
        snapshot.recall_callback_attempt_count,
        snapshot.model_callback_attempt_count,
    )
    if any(type(value) is not int or value not in {0, 1} for value in count_fields):
        return False
    if snapshot.fatal_stored:
        return False
    if (
        snapshot.base_block_registration_completed
        and snapshot.base_block_registration_attempt_count != 1
    ):
        return False
    if snapshot.recall_callback_attempt_count == 0 and (
        snapshot.recall_callback_completed or snapshot.recall_fanout_state is not None
    ):
        return False
    if snapshot.recall_callback_completed != (snapshot.recall_fanout_state is not None):
        return False
    if snapshot.recall_callback_completed and capture.recall_state != snapshot.recall_fanout_state:
        return False
    if snapshot.model_callback_completed != (snapshot.model_attempt is not None):
        return False
    if snapshot.model_callback_completed and snapshot.model_callback_attempt_count != 1:
        return False
    if snapshot.model_callback_attempt_count == 0 and snapshot.selection_evidence is not None:
        return False
    if capture.model_attempt is None:
        if snapshot.model_attempt is not None:
            return False
    else:
        try:
            expected = _AgentRunMemoryAwareModelAttemptEvidence.from_agent_run_attempt(
                capture.model_attempt
            )
        except Exception:
            return False
        if snapshot.model_attempt != expected:
            return False
    if capture.selection_state == "confirmed":
        if type(capture.selection_event) is not Event or capture.model_attempt is None:
            return False
    elif capture.selection_event is not None:
        return False
    if snapshot.model_callback_completed and capture.selection_state != "confirmed":
        return False
    return not (
        snapshot.selection_evidence is not None
        and capture.selection_state is None
        and capture.pre_model_failure is None
    )


def _exact_recall_failure(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.recall_state in _RECALL_FAILURE_REASONS
        and snapshot.recall_callback_attempt_count == 1
        and snapshot.recall_callback_completed
        and snapshot.recall_fanout_state == capture.recall_state
        and snapshot.model_callback_attempt_count == 0
        and snapshot.selection_evidence is None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _exact_selection_stop(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.selection_state in {"unavailable", "outcome_unknown"}
        and capture.selection_event is None
        and snapshot.model_callback_attempt_count == 1
        and not snapshot.model_callback_completed
        and snapshot.selection_evidence is not None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _exact_pre_model_stop(
    snapshot: _AgentRunMemoryAwareControllerSnapshot,
    *,
    capture: _HostEffectCapture,
) -> bool:
    return (
        capture.pre_model_failure is not None
        and capture.selection_state is None
        and capture.selection_event is None
        and snapshot.model_callback_attempt_count == 1
        and not snapshot.model_callback_completed
        and snapshot.selection_evidence is not None
        and snapshot.model_attempt is None
        and snapshot.poisoned
    )


def _adapt_recall_result(
    result: object,
    *,
    binding: AgentRunMemoryAwareBinding,
) -> _AgentRunMemoryRecallHostResult:
    if type(result) is not _MemoryRecallFanoutResult:
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
    result.__post_init__()
    expected_entries = binding.payload["memory_recall_providers"]
    if len(result.lanes) != len(expected_entries):
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
    for index, lane in enumerate(result.lanes):
        _validate_recall_lane_provenance(
            lane,
            expected_entry=expected_entries[index],
            index=index,
        )
    if result.fanout_state != "succeeded":
        return _empty_recall_host_result(result.fanout_state)
    slots = tuple(
        _adapt_recall_lane(lane, expected_entry=expected_entries[index], index=index)
        for index, lane in enumerate(result.lanes)
    )
    items = tuple(
        _adapt_recall_item(item, expected_entries=expected_entries) for item in result.items
    )
    return _AgentRunMemoryRecallHostResult(
        fanout_state="succeeded",
        slots=slots,
        items=items,
    )


def _adapt_recall_lane(
    lane: _MemoryRecallFanoutLaneResult,
    *,
    expected_entry: Mapping[str, Any],
    index: int,
) -> _AgentRunMemoryRecallHostSlot:
    _validate_recall_lane_provenance(
        lane,
        expected_entry=expected_entry,
        index=index,
    )
    return _AgentRunMemoryRecallHostSlot(
        provider_id=lane.provider_id,
        provider_plugin_id=lane.provider_plugin_id,
        participant_ordinal=lane.participant_ordinal,
        participant_required=lane.participant_required,
        slot_state=lane.lane_state,
        item_count=lane.item_count,
    )


def _validate_recall_lane_provenance(
    lane: _MemoryRecallFanoutLaneResult,
    *,
    expected_entry: Mapping[str, Any],
    index: int,
) -> None:
    nested = expected_entry["binding"]
    provider = nested["provider"]
    participant = nested["participant"]
    if (
        type(lane) is not _MemoryRecallFanoutLaneResult
        or lane.provider_id != provider["provider_id"]
        or lane.provider_plugin_id != provider["provider_plugin_id"]
        or lane.participant_ordinal != index
        or lane.participant_required is not participant["required"]
    ):
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)


def _adapt_recall_item(
    item: _MemoryRecallAttributedItem,
    *,
    expected_entries: list[Mapping[str, Any]],
) -> _AgentRunMemoryRecallHostItem:
    if type(item) is not _MemoryRecallAttributedItem or item.participant_ordinal >= len(
        expected_entries
    ):
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
    nested = expected_entries[item.participant_ordinal]["binding"]
    provider = nested["provider"]
    if (
        item.provider_id != provider["provider_id"]
        or item.provider_plugin_id != provider["provider_plugin_id"]
    ):
        raise ValueError(_COORDINATOR_UNAVAILABLE_REASON)
    return _AgentRunMemoryRecallHostItem(
        provider_id=item.provider_id,
        provider_plugin_id=item.provider_plugin_id,
        participant_ordinal=item.participant_ordinal,
        item_ordinal=item.item_ordinal,
        text=item.text,
    )


def _empty_recall_host_result(state: str) -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(
        fanout_state=(
            state
            if state in _RECALL_FAILURE_REASONS or state == "outcome_unknown"
            else "unavailable"
        ),
        slots=(),
        items=(),
    )


def _close_failure_then_observe(
    *,
    execution_owner: object,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    observe: _PreparedMemoryObserveProfileCoordination,
    observe_envelope: _SealedMemoryObserveEnvelope,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    vault: SecretVault | None,
) -> _AgentRunMemoryAwareCoordinationResult:
    terminal = _write_memory_aware_failure_terminal(
        app_home=app_home,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        lifecycle=lifecycle,
        agent_run_invocation_id=invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
    )
    if terminal.state != "failed":
        return _nonterminal_result(
            app_home=app_home,
            lifecycle=lifecycle,
            invocation_id=invocation_id,
            attempt=attempt,
            terminal_state=terminal.state,
        )
    result = _result(
        app_home=app_home,
        state="failed",
        reason=terminal.reason,
        invocation_id=invocation_id,
        lifecycle=lifecycle,
        attempt=attempt,
        trace_event=terminal.trace_event,
    )
    _observe_known_terminal(
        execution_owner=execution_owner,
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        observe=observe,
        envelope=observe_envelope,
        initiator=initiator,
        lifecycle=lifecycle,
        invocation_id=invocation_id,
        expected_state="failed",
        expected_failure_reason=terminal.reason,
        vault=vault,
    )
    return result


def _observe_known_terminal(
    *,
    execution_owner: object,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    observe: _PreparedMemoryObserveProfileCoordination,
    envelope: _SealedMemoryObserveEnvelope,
    initiator: AgentRunInitiator,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
    expected_state: str,
    expected_failure_reason: str | None,
    vault: SecretVault | None,
) -> None:
    def terminal_gate() -> str | None:
        return execution_owner._inspect_postterminal_observe_flow(
            _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
            lifecycle=lifecycle,
            agent_run_invocation_id=invocation_id,
            expected_state=expected_state,
            expected_failure_reason=expected_failure_reason,
        )

    try:
        if terminal_gate() is not None:
            return
        _invoke_memory_observe_profile_plan(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prepared_owner=observe,
            envelope=envelope,
            command_origin=initiator.command_origin,
            vault=vault,
            revalidate_outer_flow=terminal_gate,
        )
    except Exception:
        return


def _initialized_prefix_is_exact(
    *,
    app_home: Path,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
) -> bool:
    try:
        facts = read_agent_run_facts(app_home=app_home, job_id=lifecycle.job_id)
        return agent_run_initialized_prefix_matches(
            facts,
            identity=lifecycle_identity(
                lifecycle=lifecycle,
                agent_run_invocation_id=invocation_id,
            ),
        )
    except Exception:
        return False


def _validated_failure_reason(reason: str) -> str:
    return select_agent_run_memory_aware_failure_reason((reason,))


def _nonterminal_result(
    *,
    app_home: Path,
    lifecycle: AgentRunLifecycle,
    invocation_id: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    terminal_state: str,
) -> _AgentRunMemoryAwareCoordinationResult:
    return _result(
        app_home=app_home,
        state=("outcome_unknown" if terminal_state == "outcome_unknown" else "unavailable"),
        reason=(
            OUTCOME_UNKNOWN_REASON
            if terminal_state == "outcome_unknown"
            else (
                LIFECYCLE_INVALID_REASON
                if terminal_state == "structural_invalid"
                else TERMINALIZATION_UNAVAILABLE_REASON
            )
        ),
        invocation_id=invocation_id,
        lifecycle=lifecycle,
        attempt=attempt,
    )


def _result(
    *,
    app_home: Path,
    state: str,
    reason: str,
    invocation_id: str,
    lifecycle: AgentRunLifecycle | None = None,
    attempt: AgentRunBoundModelAttemptResult | None = None,
    response: AgentRunResponse | None = None,
    trace_event: Event | None = None,
) -> _AgentRunMemoryAwareCoordinationResult:
    return _AgentRunMemoryAwareCoordinationResult(
        app_home=app_home,
        invocation_state=state,
        invocation_reason=reason,
        agent_run_invocation_id=invocation_id,
        job_id=None if lifecycle is None else lifecycle.job_id,
        run_id=None if lifecycle is None else lifecycle.run_id,
        move_id=None if lifecycle is None else lifecycle.move_id,
        child_model_invocation_id=(None if attempt is None else attempt.child_model_invocation_id),
        response_envelope=response,
        trace_event_id=None if trace_event is None else trace_event.id,
        trace_event_sequence=None if trace_event is None else trace_event.sequence,
    )


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except TypeError, ValueError, AttributeError:
        return False
