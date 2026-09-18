"""Strict Memory-prefix facts for agent-run classification."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_selection_recorded_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EVENT_SOURCE
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MemoryOperationInvocationValidationError,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs.fact_contracts import _deduplicate, _exact_count_error
from branespace.kernel.services.agent_runs.parent_facts import _agent_event_touches, _ParentFacts


@dataclass(frozen=True, slots=True)
class _MemoryRecallOperationFacts:
    slot: Mapping[str, Any]
    intent_event: Event | None
    intent_payload: Mapping[str, Any] | None
    outcome_event: Event | None
    outcome_payload: Mapping[str, Any] | None

    @property
    def events(self) -> tuple[Event, ...]:
        return tuple(
            event for event in (self.intent_event, self.outcome_event) if event is not None
        )


@dataclass(frozen=True, slots=True)
class _MemoryAwarePrefixFacts:
    recall_candidates: tuple[Event, ...] = ()
    recall_events: tuple[Event, ...] = ()
    selection_candidates: tuple[Event, ...] = ()
    selection_event: Event | None = None
    errors: tuple[str, ...] = ()


def _read_memory_aware_prefix_facts(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
) -> _MemoryAwarePrefixFacts:
    if parent.execution_profile != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        return _MemoryAwarePrefixFacts()

    invocation_id = parent.job_metadata["agent_run_invocation_id"]
    memory_operation_events = tuple(
        event
        for event in all_events
        if event.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
    )
    raw_recall_candidates = tuple(
        event
        for event in memory_operation_events
        if event.payload.get("parent_operation_id") == invocation_id
        and (
            event.payload.get("capability_name") == MEMORY_RECALL_CAPABILITY_NAME
            or event.payload.get("binding_schema_id") == MEMORY_RECALL_BINDING_SCHEMA_ID
            or event.payload.get("authority_scope_schema_id")
            == MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        )
    )
    raw_recall_candidate_ids = {event.id for event in raw_recall_candidates}
    seeded_operation_ids = {
        operation_id
        for event in raw_recall_candidates
        if isinstance((operation_id := event.payload.get("operation_id")), str) and operation_id
    }
    recall_candidates = tuple(
        sorted(
            (
                event
                for event in memory_operation_events
                if event.id in raw_recall_candidate_ids
                or event.payload.get("operation_id") in seeded_operation_ids
            ),
            key=lambda event: event.sequence,
        )
    )
    recall_candidate_ids = {event.id for event in recall_candidates}
    non_recall_same_parent_candidates = tuple(
        event
        for event in memory_operation_events
        if event.payload.get("parent_operation_id") == invocation_id
        and event.id not in recall_candidate_ids
    )
    selection_candidates = tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE
        and _agent_event_touches(event, parent)
    )
    errors: list[str] = []
    preterminal_non_recall_candidates = tuple(
        event
        for event in non_recall_same_parent_candidates
        if not _memory_operation_is_proven_postterminal(parent=parent, event=event)
    )
    if preterminal_non_recall_candidates:
        errors.append(
            "same-parent non-Recall Memory operation facts must follow "
            "the terminal agent lifecycle."
        )
    grouped: dict[
        str,
        dict[str, list[tuple[Event, Mapping[str, Any]]]],
    ] = {}
    bound_slots = tuple(parent.job_metadata["memory_recall_providers"])
    slots_by_ordinal = {slot["participant_ordinal"]: slot for slot in bound_slots}

    for event in recall_candidates:
        try:
            if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
                payload = parse_memory_operation_intent_payload(event.payload)
                kind = "intent"
            else:
                payload = parse_memory_operation_outcome_payload(event.payload)
                kind = "outcome"
        except MemoryOperationInvocationValidationError:
            errors.append("Memory Recall operation payload is malformed.")
            continue
        if (
            payload["capability_name"] != MEMORY_RECALL_CAPABILITY_NAME
            or payload["parent_operation_id"] != invocation_id
        ):
            errors.append("Memory Recall operation parent lineage is invalid.")
            continue
        event_valid = True
        if event.source != MEMORY_OPERATION_EVENT_SOURCE:
            errors.append("Memory Recall operation source is invalid.")
            event_valid = False
        if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
            errors.append("Memory Recall operation actor is invalid.")
            event_valid = False
        if event.sequence <= parent.move_running_event.sequence:
            errors.append("Memory Recall facts must follow the Move-running event.")
            event_valid = False
        slot = slots_by_ordinal.get(payload["provider_ordinal"])
        if slot is None or not _memory_recall_payload_matches_slot(payload, slot):
            errors.append("Memory Recall operation does not match a bound provider slot.")
            continue
        if not event_valid:
            continue
        operation = grouped.setdefault(
            payload["operation_id"],
            {"intent": [], "outcome": []},
        )
        operation[kind].append((event, payload))

    operations: list[_MemoryRecallOperationFacts] = []
    slot_operation_counts: dict[int, int] = {}
    for grouped_events in grouped.values():
        intents = grouped_events["intent"]
        outcomes = grouped_events["outcome"]
        operation_valid = True
        if len(intents) > 1:
            errors.append(_exact_count_error("Memory Recall intent event", len(intents)))
            operation_valid = False
        if len(outcomes) > 1:
            errors.append(_exact_count_error("Memory Recall outcome event", len(outcomes)))
            operation_valid = False
        intent_event, intent_payload = intents[0] if len(intents) == 1 else (None, None)
        outcome_event, outcome_payload = outcomes[0] if len(outcomes) == 1 else (None, None)
        if outcome_event is not None and intent_event is None:
            errors.append("Memory Recall outcome exists without one canonical intent.")
            operation_valid = False
        if (
            intent_event is not None
            and outcome_event is not None
            and (
                not _memory_operation_identity_matches(intent_payload, outcome_payload)
                or intent_event.sequence >= outcome_event.sequence
            )
        ):
            errors.append("Memory Recall intent and outcome lineage is invalid.")
            operation_valid = False
        canonical_payload = intent_payload or outcome_payload
        if canonical_payload is None or not operation_valid:
            continue
        slot = slots_by_ordinal[canonical_payload["provider_ordinal"]]
        ordinal = slot["participant_ordinal"]
        slot_operation_counts[ordinal] = slot_operation_counts.get(ordinal, 0) + 1
        operations.append(
            _MemoryRecallOperationFacts(
                slot=slot,
                intent_event=intent_event,
                intent_payload=intent_payload,
                outcome_event=outcome_event,
                outcome_payload=outcome_payload,
            )
        )
    if any(count > 1 for count in slot_operation_counts.values()):
        errors.append("Memory Recall provider slot has multiple operation groups.")
    operations.sort(key=lambda operation: operation.slot["participant_ordinal"])
    operations_by_ordinal = {
        operation.slot["participant_ordinal"]: operation for operation in operations
    }
    for current in operations:
        current_ordinal = current.slot["participant_ordinal"]
        if any(
            slot["participant_required"]
            and not _memory_recall_operation_succeeded(
                operations_by_ordinal.get(slot["participant_ordinal"])
            )
            for slot in bound_slots[:current_ordinal]
        ):
            errors.append("Memory Recall facts continue after an incomplete required provider.")
            break
    for previous, current in zip(operations, operations[1:], strict=False):
        if max(event.sequence for event in previous.events) >= min(
            event.sequence for event in current.events
        ):
            errors.append("Memory Recall provider operations are not sequentially ordered.")
            break

    selection_event: Event | None = None
    selection_payload: Mapping[str, Any] | None = None
    if len(selection_candidates) > 1:
        errors.append(_exact_count_error("Memory selection event", len(selection_candidates)))
    elif len(selection_candidates) == 1:
        candidate = selection_candidates[0]
        try:
            parsed = parse_agent_run_memory_selection_recorded_payload(candidate.payload)
        except AgentRunMemoryAwareContractValidationError:
            errors.append("Memory selection payload is malformed.")
        else:
            expected_fields = {
                "agent_run_invocation_id": invocation_id,
                "job_id": parent.job.id,
                "run_id": parent.run.id,
                "move_id": parent.move.id,
                "agent_provider_id": parent.job_metadata["agent_provider_id"],
                "agent_provider_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
                "execution_profile": parent.execution_profile,
                "binding_digest": parent.job_metadata["binding_digest"],
                "agent_authority_scope_schema_id": parent.job_metadata[
                    "agent_authority_scope_schema_id"
                ],
                "agent_authority_scope_digest": parent.job_metadata["agent_authority_scope_digest"],
            }
            if any(parsed[field] != value for field, value in expected_fields.items()):
                errors.append("Memory selection identities do not match the parent lifecycle.")
            elif candidate.source != AGENT_RUN_EVENT_SOURCE:
                errors.append("Memory selection source is invalid.")
            elif candidate.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
                errors.append("Memory selection actor is invalid.")
            else:
                selection_event = candidate
                selection_payload = parsed
        if candidate.sequence <= parent.move_running_event.sequence:
            errors.append("Memory selection must follow the Move-running event.")
        if any(event.sequence >= candidate.sequence for event in recall_candidates):
            errors.append("Memory Recall facts must precede Memory selection.")

    if selection_payload is not None:
        errors.extend(
            _memory_recall_selection_errors(
                bound_slots=bound_slots,
                operations=tuple(operations),
                selection_payload=selection_payload,
            )
        )

    return _MemoryAwarePrefixFacts(
        recall_candidates=recall_candidates,
        recall_events=tuple(
            sorted(
                (event for operation in operations for event in operation.events),
                key=lambda event: event.sequence,
            )
        ),
        selection_candidates=selection_candidates,
        selection_event=selection_event,
        errors=tuple(_deduplicate(errors)),
    )


def _memory_operation_is_proven_postterminal(
    *,
    parent: _ParentFacts,
    event: Event,
) -> bool:
    terminal = parent.terminal_lifecycle_events
    return (
        bool(terminal)
        and event.payload.get("parent_operation_id")
        == parent.job_metadata["agent_run_invocation_id"]
        and event.sequence > terminal[-1].sequence
    )


def _memory_recall_payload_matches_slot(
    payload: Mapping[str, Any],
    slot: Mapping[str, Any],
) -> bool:
    return (
        payload["selected_provider_id"] == slot["provider_id"]
        and payload["selected_provider_plugin_id"] == slot["provider_plugin_id"]
        and payload["provider_ordinal"] == slot["participant_ordinal"]
        and payload["provider_required"] is slot["participant_required"]
        and payload["binding_digest"] == slot["binding_digest"]
        and payload["authority_scope_schema_id"] == slot["authority_scope_schema_id"]
        and payload["authority_scope_digest"] == slot["authority_scope_digest"]
    )


def _memory_operation_identity_matches(
    intent_payload: Mapping[str, Any] | None,
    outcome_payload: Mapping[str, Any] | None,
) -> bool:
    if intent_payload is None or outcome_payload is None:
        return False
    return all(
        intent_payload[field] == outcome_payload[field]
        for field in MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS
    )


def _memory_recall_operation_succeeded(
    operation: _MemoryRecallOperationFacts | None,
) -> bool:
    return (
        operation is not None
        and operation.intent_event is not None
        and operation.outcome_event is not None
        and operation.outcome_payload is not None
        and operation.outcome_payload["outcome_state"] == "success"
    )


def _memory_recall_selection_errors(
    *,
    bound_slots: tuple[Mapping[str, Any], ...],
    operations: tuple[_MemoryRecallOperationFacts, ...],
    selection_payload: Mapping[str, Any],
) -> tuple[str, ...]:
    errors: list[str] = []
    selection_slots = tuple(selection_payload["memory_recall_slots"])
    if not selection_payload["recall_attempted"]:
        if selection_slots or operations:
            errors.append("skipped Memory Recall must not have slots or operation facts.")
        return tuple(errors)
    if len(selection_slots) != len(bound_slots):
        errors.append("Memory selection slots do not match the bound Recall plan.")
        return tuple(errors)

    operations_by_ordinal: dict[int, tuple[_MemoryRecallOperationFacts, ...]] = {}
    for slot in bound_slots:
        ordinal = slot["participant_ordinal"]
        operations_by_ordinal[ordinal] = tuple(
            operation
            for operation in operations
            if operation.slot["participant_ordinal"] == ordinal
        )
    for bound, selected in zip(bound_slots, selection_slots, strict=True):
        if any(
            selected[field] != bound[bound_field]
            for field, bound_field in (
                ("provider_id", "provider_id"),
                ("provider_plugin_id", "provider_plugin_id"),
                ("participant_ordinal", "participant_ordinal"),
                ("participant_required", "participant_required"),
            )
        ):
            errors.append("Memory selection slot does not match its bound Recall provider.")
            continue
        slot_operations = operations_by_ordinal[selected["participant_ordinal"]]
        state = selected["slot_state"]
        if state == "optional_failed":
            if len(slot_operations) > 1:
                errors.append("optional-failed Memory slot has multiple operation groups.")
            continue
        if len(slot_operations) != 1:
            errors.append("successful Memory slot requires one Recall operation group.")
            continue
        operation = slot_operations[0]
        outcome = operation.outcome_payload
        if (
            operation.intent_event is None
            or outcome is None
            or outcome["outcome_state"] != "success"
        ):
            errors.append("successful Memory slot requires one successful Recall outcome.")
            continue
        expected_count = selected["recalled_item_count"]
        if outcome["recall_item_count"] != expected_count:
            errors.append("Memory Recall outcome count does not match its selection slot.")
    return tuple(_deduplicate(errors))
