"""Strict bound-model child facts for agent-run classification."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_aware_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload_for_initiator,
    parse_agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_RISK_CLASS,
    AgentRunContractValidationError,
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_GENERIC_RESPONSE_INVALID_REASON,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    ModelInvocationValidationError,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs.fact_contracts import (
    _deduplicate,
    _exact_count_error,
    _strictly_increasing,
)
from branespace.kernel.services.agent_runs.memory_facts import _MemoryAwarePrefixFacts
from branespace.kernel.services.agent_runs.parent_facts import (
    _agent_event_touches,
    _initiator_from_job_metadata,
    _ParentFacts,
)

_MODEL_CHILD_COMMAND = "kernel.capability_invocations.invoke"

_MODEL_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


@dataclass(frozen=True, slots=True)
class _ChildFacts:
    intent_candidates: tuple[Event, ...]
    started_candidates: tuple[Event, ...]
    terminal_candidates: tuple[Event, ...]
    trace_candidates: tuple[Event, ...]
    intent_event: Event | None
    started_event: Event | None
    terminal_event: Event | None
    trace_event: Event | None
    child_model_invocation_id: str | None
    errors: tuple[str, ...]

    @property
    def intent_recorded(self) -> bool:
        return self.intent_event is not None and not any(
            error.startswith("model intent") for error in self.errors
        )

    @property
    def complete(self) -> bool:
        return (
            not self.errors
            and self.intent_event is not None
            and self.started_event is not None
            and self.terminal_event is not None
            and self.trace_event is not None
        )

    @property
    def incomplete_errors(self) -> tuple[str, ...]:
        if not (
            self.intent_candidates
            or self.started_candidates
            or self.terminal_candidates
            or self.trace_candidates
        ):
            return ()
        errors: list[str] = []
        if self.intent_event is None:
            errors.append("child model attempt has no canonical intent event.")
        if self.started_event is None:
            errors.append("child model attempt has no canonical started event.")
        if self.terminal_event is None:
            errors.append("child model attempt has no canonical terminal event.")
        if self.trace_event is None:
            errors.append("child model attempt has no canonical trace event.")
        return tuple(errors)

    @property
    def candidate_events(self) -> tuple[Event, ...]:
        return (
            *self.intent_candidates,
            *self.started_candidates,
            *self.terminal_candidates,
            *self.trace_candidates,
        )

    @property
    def candidate_event_ids(self) -> tuple[str, ...]:
        return tuple(event.id for event in self.candidate_events)


def _read_child_facts(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
    memory_prefix: _MemoryAwarePrefixFacts,
) -> _ChildFacts:
    parent_intent_candidates = tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and _agent_event_touches(event, parent)
    )
    errors: list[str] = []
    intent_event: Event | None = None
    child_invocation_id: str | None = None
    child_ids = {
        value
        for event in parent_intent_candidates
        if isinstance((value := event.payload.get("child_model_invocation_id")), str) and value
    }
    intent_candidates = tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and (
            _agent_event_touches(event, parent)
            or event.payload.get("child_model_invocation_id") in child_ids
        )
    )
    if len(intent_candidates) > 1:
        errors.append(_exact_count_error("model intent event", len(intent_candidates)))
    elif len(intent_candidates) == 1:
        candidate = intent_candidates[0]
        intent_errors, parsed = _intent_errors(
            candidate,
            parent=parent,
            memory_prefix=memory_prefix,
        )
        errors.extend(intent_errors)
        if not intent_errors and parsed is not None:
            intent_event = candidate
            child_invocation_id = parsed["child_model_invocation_id"]
            child_ids = {child_invocation_id}

    started_candidates = tuple(
        event
        for event in all_events
        if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
        and event.payload.get("invocation_id") in child_ids
    )
    terminal_candidates = tuple(
        event
        for event in all_events
        if event.event_type in _MODEL_TERMINAL_EVENT_TYPES
        and event.payload.get("invocation_id") in child_ids
    )
    trace_candidates = tuple(
        event
        for event in all_events
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") in child_ids
    )

    started_event, started_payload = _single_started_event(
        started_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        errors=errors,
    )
    terminal_event, terminal_payload = _single_terminal_event(
        terminal_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        started_payload=started_payload,
        errors=errors,
    )
    trace_event, trace_payload = _single_child_trace_event(
        trace_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        errors=errors,
    )

    if intent_event is None and (started_candidates or terminal_candidates or trace_candidates):
        errors.append("child model facts exist without one canonical intent event.")
    if terminal_event is not None and started_event is None:
        errors.append("model terminal event exists without one canonical started event.")
    if trace_event is not None and terminal_event is None:
        errors.append("child trace event exists without one canonical terminal event.")
    if terminal_payload is not None and trace_payload is not None:
        expected_trace_state = {
            "completed": "succeeded",
            "failed": "provider_failed",
            "response_invalid": "response_invalid",
        }[terminal_payload["terminal_state"]]
        if trace_payload["invocation_state"] != expected_trace_state:
            errors.append("child trace state does not match model terminal state.")
        if (
            terminal_payload["terminal_state"] == "failed"
            and terminal_payload["provider_error_reason"] != trace_payload["provider_error_reason"]
        ):
            errors.append("child trace provider-failure code does not match model terminal code.")

    ordered = tuple(
        event
        for event in (intent_event, started_event, terminal_event, trace_event)
        if event is not None
    )
    if ordered:
        if ordered[0].sequence <= parent.move_running_event.sequence:
            errors.append("model attempt facts must follow the Move-running event.")
        if not _strictly_increasing(ordered):
            errors.append("model attempt facts are not in canonical order.")
    if any(
        event.sequence <= parent.move_running_event.sequence
        for event in (
            *intent_candidates,
            *started_candidates,
            *terminal_candidates,
            *trace_candidates,
        )
    ):
        errors.append("model attempt facts must follow the Move-running event.")
    candidate_order = tuple(
        candidates[0]
        for candidates in (
            intent_candidates,
            started_candidates,
            terminal_candidates,
            trace_candidates,
        )
        if len(candidates) == 1
    )
    if candidate_order and not _strictly_increasing(candidate_order):
        errors.append("model attempt facts are not in canonical order.")

    return _ChildFacts(
        intent_candidates=intent_candidates,
        started_candidates=started_candidates,
        terminal_candidates=terminal_candidates,
        trace_candidates=trace_candidates,
        intent_event=intent_event,
        started_event=started_event,
        terminal_event=terminal_event,
        trace_event=trace_event,
        child_model_invocation_id=child_invocation_id,
        errors=tuple(_deduplicate(errors)),
    )


def _memory_selection_errors(
    *,
    parent: _ParentFacts,
    memory_prefix: _MemoryAwarePrefixFacts,
    child: _ChildFacts,
) -> tuple[str, ...]:
    if parent.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        return ()
    errors = list(memory_prefix.errors)
    for candidate in child.intent_candidates:
        selection = memory_prefix.selection_event
        if (
            selection is None
            or candidate.payload.get("memory_selection_event_id") != selection.id
            or selection.sequence >= candidate.sequence
        ):
            errors.append("model intent does not name the canonical Memory selection event.")
    return tuple(_deduplicate(errors))


def _intent_errors(
    event: Event,
    *,
    parent: _ParentFacts,
    memory_prefix: _MemoryAwarePrefixFacts,
) -> tuple[tuple[str, ...], Mapping[str, Any] | None]:
    errors: list[str] = []
    if parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        try:
            payload = parse_agent_run_memory_aware_model_inference_intent_payload(event.payload)
        except AgentRunMemoryAwareContractValidationError:
            return ("model intent payload is malformed.",), None
        expected_fields = {
            "agent_run_invocation_id": parent.job_metadata["agent_run_invocation_id"],
            "job_id": parent.job.id,
            "run_id": parent.run.id,
            "move_id": parent.move.id,
            "initiator": parent.job_metadata["initiator"],
            "agent_provider_id": parent.job_metadata["agent_provider_id"],
            "agent_provider_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
            "model_provider_id": parent.move_metadata["model_provider_id"],
            "model_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
            "selected_model_id": parent.move_metadata["selected_model_id"],
            "execution_profile": parent.execution_profile,
            "binding_digest": parent.job_metadata["binding_digest"],
            "agent_authority_scope_schema_id": parent.job_metadata[
                "agent_authority_scope_schema_id"
            ],
            "agent_authority_scope_digest": parent.job_metadata["agent_authority_scope_digest"],
            "model_authority_scope_schema_id": parent.move_metadata[
                "model_authority_scope_schema_id"
            ],
            "model_authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
            "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
        if any(payload[field] != value for field, value in expected_fields.items()):
            errors.append("model intent identities do not match the parent lifecycle.")
        if (
            memory_prefix.selection_event is None
            or payload["memory_selection_event_id"] != memory_prefix.selection_event.id
            or memory_prefix.selection_event.sequence >= event.sequence
        ):
            errors.append("model intent does not name the canonical Memory selection event.")
    else:
        try:
            payload = parse_agent_run_model_inference_intent_payload(event.payload)
        except AgentRunContractValidationError:
            return ("model intent payload is malformed.",), None
        initiator = _initiator_from_job_metadata(parent.job_metadata)
        expected = agent_run_model_inference_intent_payload_for_initiator(
            agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
            child_model_invocation_id=payload["child_model_invocation_id"],
            job_id=parent.job.id,
            run_id=parent.run.id,
            move_id=parent.move.id,
            initiator=initiator,
            agent_provider_id=parent.job_metadata["agent_provider_id"],
            agent_provider_plugin_id=parent.job_metadata["agent_provider_plugin_id"],
            model_provider_id=parent.move_metadata["model_provider_id"],
            model_provider_plugin_id=parent.move_metadata["model_provider_plugin_id"],
            selected_model_id=parent.move_metadata["selected_model_id"],
            binding_digest=parent.job_metadata["binding_digest"],
            agent_authority_scope_digest=parent.job_metadata["agent_authority_scope_digest"],
            model_authority_scope_digest=parent.move_metadata["model_authority_scope_digest"],
            execution_profile=parent.execution_profile,
            request_schema_id=_request_schema_id_for_execution_profile(parent.execution_profile),
        )
        if payload != expected:
            errors.append("model intent identities do not match the parent lifecycle.")
    if event.source != AGENT_RUN_EVENT_SOURCE:
        errors.append("model intent source is invalid.")
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model intent actor is invalid.")
    if payload["child_model_invocation_id"] == payload["agent_run_invocation_id"]:
        errors.append("parent and child invocation identities must be distinct.")
    return tuple(errors), payload


def _single_started_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("model started event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_model_invocation_started_payload(event.payload)
    except ModelInvocationValidationError:
        errors.append("model started payload is malformed.")
        return None, None
    expected_fields = {
        "invocation_id": child_invocation_id,
        "command_name": _MODEL_CHILD_COMMAND,
        "command_origin": _initiator_from_job_metadata(parent.job_metadata).command_origin,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_model_id": parent.move_metadata["selected_model_id"],
        "request_schema_id": _request_schema_id_for_execution_profile(parent.execution_profile),
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("model started identities or metadata are invalid.")
        return None, None
    try:
        durable_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=payload["selected_provider_id"],
            provider_plugin_id=payload["selected_provider_plugin_id"],
            provider_class=payload["provider_class"],
            model_id=payload["selected_model_id"],
            data_egress_class=payload["data_egress_class"],
            connection_type_id=payload["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError:
        errors.append("model started authority metadata is invalid.")
        return None, None
    if durable_scope.digest != parent.move_metadata["model_authority_scope_digest"]:
        errors.append("model started authority metadata does not match its scope digest.")
        return None, None
    if event.source != MODEL_INVOCATION_EVENT_SOURCE:
        errors.append("model started source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model started actor is invalid.")
        return None, None
    return event, payload


def _single_terminal_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    started_payload: Mapping[str, Any] | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("model terminal event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_model_invocation_terminal_payload(event.payload)
    except ModelInvocationValidationError:
        errors.append("model terminal payload is malformed.")
        return None, None
    expected_type = {
        "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
        "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }[payload["terminal_state"]]
    expected_fields = {
        "invocation_id": child_invocation_id,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_model_id": parent.move_metadata["selected_model_id"],
        "request_schema_id": _request_schema_id_for_execution_profile(parent.execution_profile),
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("model terminal identities or metadata are invalid.")
        return None, None
    if started_payload is not None:
        for field in ("provider_class", "data_egress_class", "connection_type_id"):
            if payload[field] != started_payload[field]:
                errors.append("model started and terminal provider metadata do not match.")
                return None, None
    terminal_errors = _terminal_result_semantic_errors(payload)
    if terminal_errors:
        errors.extend(terminal_errors)
        return None, None
    if event.event_type != expected_type or event.source != MODEL_INVOCATION_EVENT_SOURCE:
        errors.append("model terminal type or source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model terminal actor is invalid.")
        return None, None
    return event, payload


def _request_schema_id_for_execution_profile(execution_profile: str) -> str:
    if agent_run_execution_profile_is_contextual(execution_profile):
        return MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
    return MODEL_INFER_REQUEST_SCHEMA_ID


def _single_child_trace_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("child model trace event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError:
        errors.append("child model trace payload is malformed.")
        return None, None
    if payload["schema_version"] != 1:
        errors.append("child model trace schema version is invalid.")
        return None, None
    expected_fields = {
        "invocation_id": child_invocation_id,
        "command_name": _MODEL_CHILD_COMMAND,
        "command_origin": _initiator_from_job_metadata(parent.job_metadata).command_origin,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "requested_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_risk_class": AGENT_RUN_RISK_CLASS,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("child model trace identities or metadata are invalid.")
        return None, None
    trace_errors = strict_child_trace_result_semantic_errors(payload)
    if trace_errors:
        errors.extend(trace_errors)
        return None, None
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        errors.append("child model trace source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("child model trace actor is invalid.")
        return None, None
    return event, payload


def _terminal_result_semantic_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    state = payload["terminal_state"]
    reason = payload["terminal_reason"]
    provider_error_type = payload["provider_error_type"]
    provider_error_reason = payload["provider_error_reason"]
    response_error = payload["response_error"]
    if state == "completed":
        valid = (
            reason == MODEL_RESPONSE_VALID_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error is None
        )
    elif state == "failed":
        valid = (
            reason == MODEL_PROVIDER_FAILED_REASON
            and provider_error_type == MODEL_PROVIDER_ERROR_TYPE
            and provider_failure_code_or_none(provider_error_reason) is not None
            and response_error is None
        )
    else:
        valid = (
            reason
            in {
                MODEL_RESPONSE_CONTRACT_INVALID_REASON,
                MODEL_GENERIC_RESPONSE_INVALID_REASON,
            }
            and provider_error_type is None
            and provider_error_reason is None
            and response_error == MODEL_RESPONSE_ERROR_TYPE
        )
    return () if valid else ("model terminal result metadata is contradictory.",)


def strict_child_trace_result_semantic_errors(
    payload: Mapping[str, Any],
) -> tuple[str, ...]:
    state = payload["invocation_state"]
    reason = payload["invocation_reason"]
    provider_error_type = payload["provider_error_type"]
    provider_error_reason = payload["provider_error_reason"]
    response_error = payload["response_error"]
    if state == "succeeded":
        valid = (
            reason == CAPABILITY_INVOCATION_SUCCEEDED_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error is None
        )
    elif state == "provider_failed":
        valid = (
            reason == CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON
            and provider_error_type == CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
            and provider_failure_code_or_none(provider_error_reason) is not None
            and response_error is None
        )
    elif state == "response_invalid":
        valid = (
            reason == CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error == CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON
        )
    else:
        valid = False
    return () if valid else ("child trace result metadata is contradictory.",)
