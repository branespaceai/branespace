"""Strict terminal shapes for agent-run fact classification."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_aware_failure_closure_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE,
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_failure_closure_payload_for_initiator,
    agent_run_model_inference_relation_participants,
    parse_agent_run_failure_closure_payload,
    validate_agent_run_model_inference_relation,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_RISK_CLASS,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.runs.managed_execution import MANAGED_AGENT_RUN_INITIATOR_KIND
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailureCode,
)
from branespace.kernel.domain.models.model_invocations import (
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    BraneValidationError,
    Relation,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.services.agent_runs.child_facts import _ChildFacts, _memory_selection_errors
from branespace.kernel.services.agent_runs.fact_contracts import (
    AGENT_RUN_COMPLETED_REASON,
    AGENT_RUN_FACTS_UNAVAILABLE_REASON,
    BOUND_MODEL_PROVENANCE_INVALID_REASON,
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
    AgentRunEventReader,
    AgentRunFactValidationResult,
    AgentRunRelationReader,
    _AgentRunFactReadUnavailable,
    _deduplicate,
    _event_exact,
    _exact_count_error,
    _strictly_increasing,
    agent_run_relation_windows,
)
from branespace.kernel.services.agent_runs.memory_facts import _MemoryAwarePrefixFacts
from branespace.kernel.services.agent_runs.parent_facts import (
    _agent_event_touches,
    _initiator_from_job_metadata,
    _ParentFacts,
)

_RELATION_READ_LIMIT = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class _RelationFacts:
    relations: tuple[Relation, ...]
    source_events: tuple[Event, ...]
    errors: tuple[str, ...]


def _outer_trace_candidates(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
) -> tuple[Event, ...]:
    invocation_id = parent.job_metadata["agent_run_invocation_id"]
    return tuple(
        event
        for event in all_events
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") == invocation_id
    )


def _failure_closure_candidates(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
) -> tuple[Event, ...]:
    return tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        and _agent_event_touches(event, parent)
    )


def _read_relation_facts(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    memory_prefix: _MemoryAwarePrefixFacts,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    all_events: tuple[Event, ...],
) -> _RelationFacts:
    targets = {(RelationTargetType.MOVE.value, parent.move.id)}
    targets.update(
        (RelationTargetType.EVENT.value, event_id) for event_id in child.candidate_event_ids
    )
    targets.update(
        (RelationTargetType.EVENT.value, event.id)
        for event in (
            *memory_prefix.recall_candidates,
            *memory_prefix.selection_candidates,
        )
    )
    evidence = parent.relation_evidence
    if evidence is None:
        found: dict[str, Relation] = {}
        try:
            for page in agent_run_relation_windows(
                relations, sorted(targets), limit=_RELATION_READ_LIMIT
            ):
                for relation in page:
                    found[relation.id] = relation
        except BraneValidationError:
            return _RelationFacts((), (), ("agent model relation rows are malformed.",))
        except Exception as exc:
            raise _AgentRunFactReadUnavailable from exc

        relation_values = tuple(sorted(found.values(), key=lambda relation: relation.id))
        reader = getattr(events, "read_agent_relation_events", None)
        acquired = {}
        if callable(reader):
            try:
                all_events = reader(tuple(sorted(targets)))
                acquired = {event.id: event for event in all_events}
            except Exception as exc:
                raise _AgentRunFactReadUnavailable from exc
    else:
        candidates, all_events = evidence
        relation_values = tuple(
            relation
            for relation in candidates
            if any((p.target_type.value, p.target_id) in targets for p in relation.participants)
        )
        acquired = {event.id: event for event in all_events}
    source_events: list[Event] = []
    errors: list[str] = []
    for relation in relation_values:
        try:
            source_event = acquired.get(relation.source_event_id)
            if source_event is None and evidence is None:
                # A contradictory projection can name an unrelated event outside
                # the canonical target set. Preserve its exact diagnostic.
                source_event = events.get_event(relation.source_event_id)
        except EventValidationError:
            source_event = None
        except Exception as exc:
            raise _AgentRunFactReadUnavailable from exc
        if source_event is None:
            errors.append("agent model relation source event is missing or malformed.")
        else:
            source_events.append(source_event)

    source_ids = {event.id for event in source_events}
    orphan_events = tuple(
        event
        for event in all_events
        if event.event_type == RELATION_CREATED_EVENT_TYPE
        and _relation_event_touches(event, targets)
        and event.id not in source_ids
    )
    if orphan_events:
        errors.append(f"orphan agent model relation source events found: {len(orphan_events)}.")
    return _RelationFacts(
        relations=relation_values,
        source_events=tuple(source_events),
        errors=tuple(_deduplicate(errors)),
    )


def _running_structural_errors(
    *,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
) -> tuple[str, ...]:
    errors = []
    if outer_candidates:
        errors.append(f"preterminal outer agent traces found: {len(outer_candidates)}.")
    if closure_candidates:
        errors.append(f"preterminal failure closure events found: {len(closure_candidates)}.")
    if relation_facts.relations or relation_facts.source_events:
        errors.append(f"preterminal agent model relations found: {len(relation_facts.relations)}.")
    return tuple(errors)


def _validate_completed_shape(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
    memory_prefix: _MemoryAwarePrefixFacts,
) -> AgentRunFactValidationResult:
    memory_errors = list(
        _memory_selection_errors(
            parent=parent,
            memory_prefix=memory_prefix,
            child=child,
        )
    )
    if (
        parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        and memory_prefix.selection_event is None
    ):
        memory_errors.append("completed Memory-aware agent run requires one Memory selection.")
    errors = [*memory_errors, *child.errors]
    if not child.complete:
        errors.append("completed agent run requires one complete canonical child fact chain.")
    elif child.terminal_event is not None:
        terminal_payload = parse_model_invocation_terminal_payload(child.terminal_event.payload)
        if terminal_payload["terminal_state"] != "completed":
            errors.append("completed agent run requires a completed child model event.")
    if closure_candidates:
        errors.append(
            f"completed agent run failure closure count must be 0; found {len(closure_candidates)}."
        )

    relation, relation_source, relation_errors = _canonical_relation(
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        required=True,
    )
    errors.extend(relation_errors)
    outer, outer_errors = _canonical_outer_trace(
        parent=parent,
        candidates=outer_candidates,
        succeeded=True,
        required=True,
    )
    errors.extend(outer_errors)
    if relation_source is not None and outer is not None and child.trace_event is not None:
        terminal_suffix = parent.terminal_lifecycle_events
        if not _strictly_increasing((child.trace_event, relation_source, outer, *terminal_suffix)):
            errors.append("completed terminal facts are not in canonical order.")
    if errors:
        if memory_errors:
            reason = MEMORY_SELECTION_PROVENANCE_INVALID_REASON
        elif child.errors or not child.complete:
            reason = BOUND_MODEL_PROVENANCE_INVALID_REASON
        else:
            reason = AGENT_RUN_LIFECYCLE_INVALID_REASON
        return _invalid_from_parent(
            parent,
            *errors,
            reason_code=reason,
            child=child,
            memory_prefix=memory_prefix,
        )
    return _result_from_facts(
        validation_state="completed",
        reason_code=AGENT_RUN_COMPLETED_REASON,
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        relation=relation,
        relation_source=relation_source,
        outer=outer,
        memory_prefix=memory_prefix,
    )


def _validate_failed_shape(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
    memory_prefix: _MemoryAwarePrefixFacts,
) -> AgentRunFactValidationResult:
    errors: list[str] = []
    closure: Event | None = None
    closure_payload: Mapping[str, Any] | None = None
    if len(closure_candidates) != 1:
        errors.append(_exact_count_error("failure closure event", len(closure_candidates)))
    else:
        candidate = closure_candidates[0]
        parsed, closure_errors = _failure_closure_payload_for_parent(
            candidate,
            parent=parent,
        )
        errors.extend(closure_errors)
        if not closure_errors and parsed is not None:
            closure = candidate
            closure_payload = parsed

    relation_required = bool(
        closure_payload is not None and closure_payload["model_relation_recorded"]
    )
    relation, relation_source, relation_errors = _canonical_relation(
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        required=relation_required,
    )
    errors.extend(relation_errors)
    outer_required = bool(closure_payload is not None and closure_payload["outer_trace_recorded"])
    outer, outer_errors = _canonical_outer_trace(
        parent=parent,
        candidates=outer_candidates,
        succeeded=False,
        required=outer_required,
        failure_reason_code=(
            None if closure_payload is None else closure_payload["failure_reason_code"]
        ),
    )
    errors.extend(outer_errors)

    if closure_payload is not None:
        if (
            closure_payload["model_relation_recorded"]
            and not closure_payload["outer_trace_recorded"]
        ):
            errors.append("failure closure model_relation_recorded requires outer_trace_recorded.")
        if closure_payload["model_intent_recorded"] is not child.intent_recorded:
            errors.append("failure closure model_intent_recorded flag is contradictory.")
        if parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE and closure_payload[
            "memory_selection_recorded"
        ] is not (memory_prefix.selection_event is not None):
            errors.append("failure closure memory_selection_recorded flag is contradictory.")
        if closure_payload["model_relation_recorded"] is not (relation is not None):
            errors.append("failure closure model_relation_recorded flag is contradictory.")
        if closure_payload["outer_trace_recorded"] is not (outer is not None):
            errors.append("failure closure outer_trace_recorded flag is contradictory.")
        if relation is not None and not child.complete:
            errors.append("failure relation reuses an incomplete or invalid child fact chain.")
        if (
            relation is not None
            and parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
            and memory_prefix.selection_event is None
        ):
            errors.append("failure relation requires one canonical Memory selection.")

    child_provenance_errors = tuple(_deduplicate((*child.errors, *child.incomplete_errors)))
    memory_provenance_errors = _memory_selection_errors(
        parent=parent,
        memory_prefix=memory_prefix,
        child=child,
    )
    observable_provenance_errors = tuple(
        _deduplicate((*memory_provenance_errors, *child_provenance_errors))
    )
    if closure_payload is not None and observable_provenance_errors:
        reason_precedence = _failure_reason_precedence_for_parent(parent)
        selected_position = reason_precedence.index(closure_payload["failure_reason_code"])
        provenance_reason = (
            MEMORY_SELECTION_PROVENANCE_INVALID_REASON
            if memory_provenance_errors
            else BOUND_MODEL_PROVENANCE_INVALID_REASON
        )
        provenance_position = reason_precedence.index(provenance_reason)
        if selected_position > provenance_position:
            errors.append(
                "failure closure reason violates observable child-fact precedence."
                if parent.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
                else "failure closure reason violates observable durable-fact precedence."
            )
            errors.extend(observable_provenance_errors)

    if closure is not None:
        first_terminal_sequence = min(
            event.sequence for event in (relation_source, outer, closure) if event is not None
        )
        prefix_candidates = (
            *memory_prefix.recall_candidates,
            *memory_prefix.selection_candidates,
            *child.candidate_events,
        )
        if any(event.sequence >= first_terminal_sequence for event in prefix_candidates):
            errors.append(
                "child model facts must precede failure terminal facts."
                if parent.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
                else "Memory and child model facts must precede failure terminal facts."
            )
        ordered_prefix = tuple(
            event
            for event in (
                *memory_prefix.recall_candidates,
                memory_prefix.selection_event,
                child.intent_event,
                child.started_event,
                child.terminal_event,
                child.trace_event,
                relation_source,
                outer,
                closure,
            )
            if event is not None
        )
        if ordered_prefix and not _strictly_increasing(
            (*ordered_prefix, *parent.terminal_lifecycle_events)
        ):
            errors.append("failed terminal facts are not in canonical order.")

    if errors:
        return _invalid_from_parent(
            parent,
            *errors,
            reason_code=AGENT_RUN_LIFECYCLE_INVALID_REASON,
            child=child,
            memory_prefix=memory_prefix,
        )
    assert closure is not None
    assert closure_payload is not None
    return _result_from_facts(
        validation_state="failed",
        reason_code=closure_payload["failure_reason_code"],
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        relation=relation,
        relation_source=relation_source,
        outer=outer,
        closure=closure,
        errors=observable_provenance_errors,
        memory_prefix=memory_prefix,
    )


def _failure_closure_payload_for_parent(
    event: Event,
    *,
    parent: _ParentFacts,
) -> tuple[Mapping[str, Any] | None, tuple[str, ...]]:
    if parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        try:
            parsed = parse_agent_run_memory_aware_failure_closure_payload(event.payload)
        except AgentRunMemoryAwareContractValidationError:
            return None, ("failure closure payload is malformed.",)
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
            "agent_authority_scope_digest": parent.job_metadata["agent_authority_scope_digest"],
            "model_authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
            "payload_persisted": False,
            "response_data_persisted": False,
        }
        if any(parsed[field] != value for field, value in expected_fields.items()):
            return parsed, ("failure closure identities do not match the lifecycle.",)
    else:
        try:
            parsed = parse_agent_run_failure_closure_payload(event.payload)
        except AgentRunContractValidationError:
            return None, ("failure closure payload is malformed.",)
        expected = agent_run_failure_closure_payload_for_initiator(
            agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
            job_id=parent.job.id,
            run_id=parent.run.id,
            move_id=parent.move.id,
            initiator=_initiator_from_job_metadata(parent.job_metadata),
            agent_provider_id=parent.job_metadata["agent_provider_id"],
            agent_provider_plugin_id=parent.job_metadata["agent_provider_plugin_id"],
            model_provider_id=parent.move_metadata["model_provider_id"],
            model_provider_plugin_id=parent.move_metadata["model_provider_plugin_id"],
            selected_model_id=parent.move_metadata["selected_model_id"],
            binding_digest=parent.job_metadata["binding_digest"],
            agent_authority_scope_digest=parent.job_metadata["agent_authority_scope_digest"],
            model_authority_scope_digest=parent.move_metadata["model_authority_scope_digest"],
            failure_reason_code=parsed["failure_reason_code"],
            model_intent_recorded=parsed["model_intent_recorded"],
            model_relation_recorded=parsed["model_relation_recorded"],
            outer_trace_recorded=parsed["outer_trace_recorded"],
            execution_profile=parent.execution_profile,
        )
        if parsed != expected:
            return parsed, ("failure closure identities do not match the lifecycle.",)
    if event.source != AGENT_RUN_EVENT_SOURCE:
        return parsed, ("failure closure source is invalid.",)
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        return parsed, ("failure closure actor is invalid.",)
    return parsed, ()


def _failure_reason_precedence_for_parent(parent: _ParentFacts) -> tuple[str, ...]:
    if parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        return tuple(AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE)
    return tuple(AGENT_RUN_FAILURE_REASON_PRECEDENCE)


def _canonical_relation(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    relation_facts: _RelationFacts,
    required: bool,
) -> tuple[Relation | None, Event | None, tuple[str, ...]]:
    expected_count = 1 if required else 0
    if len(relation_facts.relations) != expected_count:
        return (
            None,
            None,
            (
                _exact_count_error(
                    "agent model relation", len(relation_facts.relations), expected_count
                ),
            ),
        )
    if not required:
        if relation_facts.source_events:
            return None, None, ("agent model relation source event exists without a relation.",)
        return None, None, ()
    if not child.complete:
        return None, None, ("agent model relation requires complete canonical child facts.",)

    relation = relation_facts.relations[0]
    errors: list[str] = []
    try:
        validate_agent_run_model_inference_relation(relation)
    except AgentRunContractValidationError:
        errors.append("agent model relation shape is malformed.")
    expected_participants = agent_run_model_inference_relation_participants(
        move_id=parent.move.id,
        model_inference_intent_event_id=child.intent_event.id,
        model_invocation_started_event_id=child.started_event.id,
        model_invocation_terminal_event_id=child.terminal_event.id,
        model_inference_trace_event_id=child.trace_event.id,
    )
    if relation.participants != expected_participants:
        errors.append("agent model relation participants are foreign, reused, or out of order.")
    if relation.schema_version != AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION:
        errors.append("agent model relation schema version is invalid.")
    if relation.weight != 1.0:
        errors.append("agent model relation weight is invalid.")
    matching_sources = tuple(
        event for event in relation_facts.source_events if event.id == relation.source_event_id
    )
    if len(matching_sources) != 1:
        errors.append("agent model relation source event is missing or malformed.")
        return relation, None, tuple(_deduplicate(errors))
    source = matching_sources[0]
    expected_payload = {
        "relation_id": relation.id,
        "relation_type": AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
        "weight": 1.0,
        "schema_version": AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
        "participants": relation_participants_payload(expected_participants),
    }
    if not _event_exact(
        source,
        event_type=RELATION_CREATED_EVENT_TYPE,
        source=RELATION_EVENT_SOURCE,
        actor_id=parent.job_metadata["agent_provider_plugin_id"],
        payload=expected_payload,
    ):
        errors.append("agent model relation source event is invalid.")
    return relation, source, tuple(_deduplicate(errors))


def _canonical_outer_trace(
    *,
    parent: _ParentFacts,
    candidates: tuple[Event, ...],
    succeeded: bool,
    required: bool,
    failure_reason_code: str | None = None,
) -> tuple[Event | None, tuple[str, ...]]:
    expected_count = 1 if required else 0
    if len(candidates) != expected_count:
        return None, (
            _exact_count_error("outer agent trace event", len(candidates), expected_count),
        )
    if not required:
        return None, ()
    event = candidates[0]
    try:
        payload = parse_capability_invocation_trace_payload_union(event.payload)
    except CapabilityInvocationTraceValidationError:
        return None, ("outer agent trace payload is malformed.",)
    initiator = _initiator_from_job_metadata(parent.job_metadata)
    expected_fields = {
        "invocation_id": parent.job_metadata["agent_run_invocation_id"],
        "command_name": AGENT_RUN_INVOKE_COMMAND,
        "command_origin": initiator.command_origin,
        "capability_name": AGENT_RUN_CAPABILITY_NAME,
        "requested_provider_id": parent.job_metadata["agent_provider_id"],
        "selected_provider_id": parent.job_metadata["agent_provider_id"],
        "selected_provider_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "selected_capability_name": AGENT_RUN_CAPABILITY_NAME,
        "selected_risk_class": AGENT_RUN_RISK_CLASS,
        "payload_persisted": False,
        "response_data_persisted": False,
        "invocation_state": "succeeded" if succeeded else "provider_failed",
        "invocation_reason": (AGENT_RUN_COMPLETED_REASON if succeeded else failure_reason_code),
        "provider_error_type": None if succeeded else "provider_error",
        "provider_error_reason": (
            None if succeeded else CapabilityProviderFailureCode.PROVIDER_FAILED.value
        ),
        "response_error": None,
    }
    if initiator.caller_plugin_id is not None:
        expected_fields["schema_version"] = 1
        expected_fields["caller_plugin_id"] = initiator.caller_plugin_id
        if "initiator" in payload:
            expected_fields["initiator"] = None
    else:
        expected_fields["schema_version"] = (
            4 if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND else 2
        )
        expected_fields["initiator"] = initiator.payload
        if "caller_plugin_id" in payload:
            expected_fields["caller_plugin_id"] = None
    errors = []
    if any(payload.get(field) != value for field, value in expected_fields.items()):
        errors.append("outer agent trace identities or metadata are invalid.")
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        errors.append("outer agent trace source is invalid.")
    if event.actor_id != initiator.actor_id:
        errors.append("outer agent trace actor is invalid.")
    return (event if not errors else None), tuple(errors)


def _result_from_facts(
    *,
    validation_state: str,
    reason_code: str,
    parent: _ParentFacts,
    child: _ChildFacts,
    relation_facts: _RelationFacts,
    relation: Relation | None = None,
    relation_source: Event | None = None,
    outer: Event | None = None,
    closure: Event | None = None,
    errors: tuple[str, ...] = (),
    memory_prefix: _MemoryAwarePrefixFacts | None = None,
) -> AgentRunFactValidationResult:
    if relation is None and len(relation_facts.relations) == 1:
        relation = relation_facts.relations[0]
    return AgentRunFactValidationResult(
        validation_state=validation_state,
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
        job=parent.job,
        run=parent.run,
        move=parent.move,
        agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
        child_model_invocation_id=child.child_model_invocation_id,
        intent_event=child.intent_event,
        started_event=child.started_event,
        terminal_event=child.terminal_event,
        child_trace_event=child.trace_event,
        memory_recall_events=(() if memory_prefix is None else memory_prefix.recall_events),
        memory_selection_event=(None if memory_prefix is None else memory_prefix.selection_event),
        relation=relation,
        relation_source_event=relation_source,
        outer_trace_event=outer,
        failure_closure_event=closure,
    )


def _invalid_from_parent(
    parent: _ParentFacts,
    *errors: str,
    reason_code: str = AGENT_RUN_LIFECYCLE_INVALID_REASON,
    child: _ChildFacts | None = None,
    memory_prefix: _MemoryAwarePrefixFacts | None = None,
) -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="invalid",
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
        job=parent.job,
        run=parent.run,
        move=parent.move,
        agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
        child_model_invocation_id=(None if child is None else child.child_model_invocation_id),
        intent_event=None if child is None else child.intent_event,
        started_event=None if child is None else child.started_event,
        terminal_event=None if child is None else child.terminal_event,
        child_trace_event=None if child is None else child.trace_event,
        memory_recall_events=(() if memory_prefix is None else memory_prefix.recall_events),
        memory_selection_event=(None if memory_prefix is None else memory_prefix.selection_event),
    )


def _invalid_result(
    *,
    reason_code: str,
    errors: tuple[str, ...],
) -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="invalid",
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
    )


def _unavailable_result() -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="unavailable",
        reason_code=AGENT_RUN_FACTS_UNAVAILABLE_REASON,
        errors=("agent run durable facts could not be read.",),
    )


def _relation_event_touches(
    event: Event,
    targets: set[tuple[str, str]],
) -> bool:
    if event.payload.get("relation_type") != AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE:
        return False
    participants = event.payload.get("participants")
    if not isinstance(participants, Sequence) or isinstance(participants, str | bytes | bytearray):
        return False
    return any(
        isinstance(participant, Mapping)
        and (participant.get("target_type"), participant.get("target_id")) in targets
        for participant in participants
    )
