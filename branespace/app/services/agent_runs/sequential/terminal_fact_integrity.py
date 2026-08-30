"""Exact metadata-only Move fact and relation integrity for ADR-123."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveRecord,
    SequentialMoveRole,
)
from branespace.app.services.agent_runs.sequential.memory_callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agent_runs.sequential.terminal_computer_scope_integrity import (
    computer_intent_matches_immutable_delegation_scope,
    computer_reservation_identity,
)
from branespace.app.services.agent_runs.sequential.terminal_delegation_integrity import (
    final_sequential_delegation_revision_is_consistent,
)
from branespace.kernel.domain.agents.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_execution_relation_participants,
    terminalize_sequential_run_computer_operation,
    validate_sequential_run_computer_execution_terminal_intent,
    validate_sequential_run_computer_terminal_operation,
)
from branespace.kernel.domain.agents.sequential_contracts import (
    validate_agent_run_sequential_model_inference_intent_payload,
    validate_agent_run_sequential_model_input_selection_payload,
    validate_agent_run_sequential_move_metadata_payload,
)
from branespace.kernel.domain.agents.sequential_native_tool_bindings import (
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    sequential_native_tool_intent_payload,
    sequential_native_tool_relation_participants,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.image_generation_v2 import IMAGE_GENERATE_CAPABILITY_NAME
from branespace.kernel.domain.tools.web_search import WEB_SEARCH_CAPABILITY_NAME

_MODEL_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
_FACT_EVENT_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    *_MODEL_TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)

_NATIVE_TOOL_SPECS = {
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE: (
        "image_generation",
        "image_generation_binding",
        IMAGE_GENERATE_CAPABILITY_NAME,
        "image_generation",
    ),
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE: (
        "web_search",
        "web_search_binding",
        WEB_SEARCH_CAPABILITY_NAME,
        "web_search",
    ),
}


class SequentialTerminalIntegrityError(RuntimeError):
    """A required exact terminal fact/currentness proof failed."""


class SequentialTerminalIntegrityEvents(Protocol):
    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]: ...


class SequentialTerminalIntegrityRelations(Protocol):
    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


class SequentialTerminalIntegrityComputerOperations(Protocol):
    def get_operation(
        self,
        operation_id: str,
    ) -> SequentialRunComputerOperationRecord | None: ...

    def get_physical_resource_reservation(self, physical_resource_lock_id: str) -> Any | None: ...


@dataclass(frozen=True, slots=True)
class SequentialMoveFactEvidence:
    move: Move
    selection_event_id: str | None
    intent_event_id: str
    started_event_id: str | None
    terminal_event_id: str | None
    trace_event_id: str | None
    relation_id: str | None
    computer_operation: SequentialRunComputerOperationRecord | None = None
    computer_reservation_identity: tuple[str, str] | None = None


def require_sequential_inspection_move_facts(
    *,
    evidence: SequentialMoveFactEvidence,
    events: tuple[Event, ...],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    prior_recall_move: Move | None,
    prior_computer_move_count: int = 0,
) -> None:
    """Validate one bounded inspection item's exact durable fact rows."""

    if type(evidence) is not SequentialMoveFactEvidence or any(
        type(event) is not Event for event in events
    ):
        raise SequentialTerminalIntegrityError("inspection Move evidence is invalid.")
    by_id = {event.id: event for event in events}
    expected_ids = {
        value
        for value in (
            evidence.selection_event_id,
            evidence.intent_event_id,
            evidence.started_event_id,
            evidence.terminal_event_id,
            evidence.trace_event_id,
        )
        if value is not None
    }
    if len(by_id) != len(events) or set(by_id) != expected_ids:
        raise SequentialTerminalIntegrityError("inspection Move fact cardinality is invalid.")
    move_metadata = _require_move_metadata(
        evidence.move,
        metadata,
        delegation,
        prior_computer_move_count=prior_computer_move_count,
    )
    if evidence.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
        if prior_recall_move is not None:
            raise SequentialTerminalIntegrityError("Memory Move has a prior Recall reference.")
        _require_memory_facts(
            evidence,
            by_id=by_id,
            relations=relations,
            metadata=metadata,
        )
        return
    if evidence.move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        earlier = () if prior_recall_move is None else (prior_recall_move,)
        _require_model_facts(
            evidence,
            by_id=by_id,
            all_events=events,
            relations=relations,
            metadata=metadata,
            move_metadata=move_metadata,
            earlier_moves=earlier,
            expected_job_id=delegation.scope.job_id,
        )
        return
    if evidence.move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
        _require_computer_facts(
            evidence,
            by_id=by_id,
            relations=relations,
            metadata=metadata,
            move_metadata=move_metadata,
            delegation=delegation,
            operations=None,
        )
        return
    if evidence.move.move_type in _NATIVE_TOOL_SPECS:
        _require_native_tool_facts(
            evidence,
            by_id=by_id,
            relations=relations,
            metadata=metadata,
            move_metadata=move_metadata,
            expected_job_id=delegation.scope.job_id,
        )
        return
    raise SequentialTerminalIntegrityError("Move type is not admitted by this profile.")


def _require_lifecycle_facts(
    *,
    events: SequentialTerminalIntegrityEvents,
    relations: SequentialTerminalIntegrityRelations,
    computer_operations: SequentialTerminalIntegrityComputerOperations,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    moves: tuple[Move, ...],
    lifecycle: SequentialMoveLifecycleSnapshot,
) -> None:
    if len(moves) != len(lifecycle.records):
        raise SequentialTerminalIntegrityError("Move prefix cardinality changed.")
    all_events = events.list_events_by_type(event_types=_FACT_EVENT_TYPES)
    by_id = {event.id: event for event in all_events}
    if len(by_id) != len(all_events):
        raise SequentialTerminalIntegrityError("fact event identifiers are not unique.")
    evidence = tuple(
        _evidence_from_record(record, events=all_events) for record in lifecycle.records
    )
    _require_outer_fact_cardinality(
        all_events,
        evidence=evidence,
        invocation_id=metadata["invocation_id"],
    )
    seen_ids: set[str] = set()
    memory_count = 0
    computer_count = 0
    for expected_sequence, (move, record, facts) in enumerate(
        zip(moves, lifecycle.records, evidence, strict=True),
        start=1,
    ):
        if move != record.move or move.sequence != expected_sequence:
            raise SequentialTerminalIntegrityError("Move prefix is not canonical.")
        move_metadata = _require_move_metadata(
            move,
            metadata,
            delegation,
            prior_computer_move_count=computer_count,
        )
        ids = tuple(
            item
            for item in (
                facts.selection_event_id,
                facts.intent_event_id,
                facts.started_event_id,
                facts.terminal_event_id,
                facts.trace_event_id,
                facts.relation_id,
            )
            if item is not None
        )
        if seen_ids.intersection(ids) or len(ids) != len(set(ids)):
            raise SequentialTerminalIntegrityError("Move fact identifiers are reused.")
        seen_ids.update(ids)
        if record.role is SequentialMoveRole.MEMORY_RECALL:
            memory_count += 1
            _require_memory_facts(facts, by_id=by_id, relations=relations, metadata=metadata)
        elif record.role is SequentialMoveRole.MODEL_INFERENCE:
            _require_model_facts(
                facts,
                by_id=by_id,
                all_events=all_events,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                earlier_moves=moves[: expected_sequence - 1],
                expected_job_id=delegation.scope.job_id,
            )
        elif record.role is SequentialMoveRole.COMPUTER_EXECUTION:
            _require_computer_facts(
                facts,
                by_id=by_id,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                delegation=delegation,
                operations=computer_operations,
            )
            computer_count += 1
        elif record.role in {
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.WEB_SEARCH,
        }:
            _require_native_tool_facts(
                facts,
                by_id=by_id,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                expected_job_id=delegation.scope.job_id,
            )
        else:
            raise SequentialTerminalIntegrityError("Move role is not admitted by this profile.")
    if memory_count > 1 or (metadata["binding"]["memory_mode"] == "disabled" and memory_count):
        raise SequentialTerminalIntegrityError("Memory Recall Move cardinality is invalid.")
    _require_final_delegation_revision(delegation, completed_computer_count=computer_count)


def _evidence_from_record(
    record: SequentialMoveRecord,
    *,
    events: tuple[Event, ...],
) -> SequentialMoveFactEvidence:
    if type(record) is not SequentialMoveRecord or record.terminal is None:
        raise SequentialTerminalIntegrityError("terminal Move lacks lifecycle evidence.")
    terminal_ids = record.terminal.terminal_event_ids
    selection_id = (
        record.intent.supporting_event_ids[0] if record.intent.supporting_event_ids else None
    )
    started_id = None
    if record.role is SequentialMoveRole.MODEL_INFERENCE:
        intent = next((item for item in events if item.id == record.intent.intent_event_id), None)
        child_id = None if intent is None else intent.payload.get("child_model_invocation_id")
        started = tuple(
            item
            for item in events
            if item.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and item.payload.get("invocation_id") == child_id
        )
        if len(started) > 1:
            raise SequentialTerminalIntegrityError("model started fact is duplicated.")
        started_id = None if not started else started[0].id
    native_tool = record.role in {
        SequentialMoveRole.IMAGE_GENERATION,
        SequentialMoveRole.WEB_SEARCH,
    }
    return SequentialMoveFactEvidence(
        move=record.move,
        selection_event_id=selection_id,
        intent_event_id=record.intent.intent_event_id,
        started_event_id=started_id,
        terminal_event_id=(None if native_tool or not terminal_ids else terminal_ids[0]),
        trace_event_id=(
            terminal_ids[0]
            if native_tool and terminal_ids
            else (terminal_ids[1] if len(terminal_ids) > 1 else None)
        ),
        relation_id=record.terminal.relation_id,
    )


def _require_move_metadata(
    move: Move,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    *,
    prior_computer_move_count: int | None = None,
) -> Mapping[str, Any]:
    try:
        value = validate_agent_run_sequential_move_metadata_payload(move.payload)
    except Exception as exc:
        raise SequentialTerminalIntegrityError("Move metadata is invalid.") from exc
    binding = metadata["binding"]
    if prior_computer_move_count is not None:
        if type(prior_computer_move_count) is not int or prior_computer_move_count < 0:
            raise SequentialTerminalIntegrityError("prior computer Move count is invalid.")
        expected_revision = 1 + (2 * prior_computer_move_count)
        if move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
            expected_revision += 1
    elif delegation.state is SequentialRunDelegationState.REVOKED:
        expected_revision = delegation.revision - 1
    elif delegation.state is SequentialRunDelegationState.CLOSED:
        expected_revision = delegation.revision - (
            2
            if delegation.terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED
            else 1
        )
    else:
        expected_revision = delegation.revision
    common = (
        value["invocation_id"] == metadata["invocation_id"]
        and value["agent_provider_id"] == metadata["agent_provider_id"]
        and value["agent_provider_plugin_id"] == metadata["agent_provider_plugin_id"]
        and value["execution_profile"] == metadata["execution_profile"]
        and value["binding_digest"] == metadata["binding_digest"]
        and value["authority_scope_schema_id"] == metadata["authority_scope_schema_id"]
        and value["authority_scope_digest"] == metadata["authority_scope_digest"]
        and value["delegation_id"] == delegation.delegation_id
        and value["delegation_scope_digest"] == delegation.delegation_scope_digest
        and value["delegation_revision_at_admission"] == expected_revision
    )
    if move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
        exact_role = (
            value["move_role"] == "memory_recall"
            and value["role_binding_digest"] == binding["memory_recall_binding_digest"]
            and value["memory_provider_id"] == binding["memory_recall_provider_id"]
            and value["memory_plugin_id"] == binding["memory_plugin_id"]
            and value["memory_authority_scope_digest"]
            == binding["memory_recall_authority_scope_digest"]
        )
    elif move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        exact_role = (
            value["move_role"] == "model_inference"
            and value["role_binding_digest"] == metadata["binding_digest"]
            and value["model_provider_id"] == binding["model_provider_id"]
            and value["model_provider_plugin_id"] == binding["model_provider_plugin_id"]
            and value["model_id"] == binding["model_id"]
            and value["model_authority_scope_digest"] == binding["model_authority_scope_digest"]
        )
    elif move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
        computer = binding["computer_binding"]
        exact_role = (
            value["move_role"] == "computer_execution"
            and value["role_binding_digest"] == sequential_computer_binding_digest(computer)
            and value["computer_provider_id"] == computer["provider_id"]
            and value["computer_provider_plugin_id"] == computer["provider_plugin_id"]
            and value["resource_reference"] == computer["resource_reference"]
            and value["allowance_ordinal"] == (prior_computer_move_count or 0) + 1
        )
    elif move.move_type in _NATIVE_TOOL_SPECS:
        role, binding_field, _capability_name, field_prefix = _NATIVE_TOOL_SPECS[move.move_type]
        try:
            tool_binding = SequentialNativeToolBinding(binding[binding_field])
        except (KeyError, TypeError, ValueError) as exc:
            raise SequentialTerminalIntegrityError("native-tool binding is unavailable.") from exc
        tool = tool_binding.payload
        exact_role = (
            value["move_role"] == role
            and value["role_binding_digest"] == tool_binding.digest
            and value[f"{field_prefix}_provider_id"] == tool["provider_id"]
            and value[f"{field_prefix}_provider_plugin_id"] == tool["provider_plugin_id"]
            and value[f"{field_prefix}_model_id"] == tool["model_id"]
            and value[f"{field_prefix}_authority_scope_digest"] == tool["authority_scope_digest"]
        )
    else:
        raise SequentialTerminalIntegrityError("Move type is not admitted by this profile.")
    if not common or not exact_role:
        raise SequentialTerminalIntegrityError("Move lineage does not match the Run.")
    return value


def _require_memory_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
) -> None:
    if (
        facts.selection_event_id is not None
        or facts.started_event_id is not None
        or facts.trace_event_id is not None
    ):
        raise SequentialTerminalIntegrityError("Memory fact shape is invalid.")
    intent = by_id.get(facts.intent_event_id)
    try:
        payload = parse_memory_operation_intent_payload(intent.payload)  # type: ignore[union-attr]
    except Exception as exc:
        raise SequentialTerminalIntegrityError("Memory intent is invalid.") from exc
    binding = metadata["binding"]
    if (
        type(intent) is not Event
        or intent.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        or intent.source != MEMORY_OPERATION_EVENT_SOURCE
        or intent.actor_id != metadata["agent_provider_plugin_id"]
        or payload["parent_operation_id"] != metadata["invocation_id"]
        or payload["capability_name"] != MEMORY_RECALL_CAPABILITY_NAME
        or payload["selected_provider_id"] != binding["memory_recall_provider_id"]
        or payload["selected_provider_plugin_id"] != binding["memory_plugin_id"]
        or payload["binding_digest"] != binding["memory_recall_binding_digest"]
        or payload["authority_scope_digest"] != binding["memory_recall_authority_scope_digest"]
    ):
        raise SequentialTerminalIntegrityError("Memory intent lineage is invalid.")
    outcome = None if facts.terminal_event_id is None else by_id.get(facts.terminal_event_id)
    if outcome is not None:
        try:
            outcome_payload = parse_memory_operation_outcome_payload(outcome.payload)
        except Exception as exc:
            raise SequentialTerminalIntegrityError("Memory outcome is invalid.") from exc
        common = set(payload) - {"payload_persisted", "response_data_persisted"}
        if (
            outcome.event_type != MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
            or outcome.source != MEMORY_OPERATION_EVENT_SOURCE
            or outcome.actor_id != intent.actor_id
            or any(outcome_payload[field] != payload[field] for field in common)
            or not intent.sequence < outcome.sequence
        ):
            raise SequentialTerminalIntegrityError("Memory outcome lineage is invalid.")
    if facts.move.state is MoveState.COMPLETED:
        if outcome is None or facts.relation_id is None:
            raise SequentialTerminalIntegrityError("completed Memory Move lacks facts.")
        participants = _memory_participants(facts, outcome.id)
        _require_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE, participants)
    elif facts.move.state is MoveState.FAILED:
        _require_no_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE)
    elif facts.move.state is MoveState.RUNNING:
        if outcome is not None:
            raise SequentialTerminalIntegrityError("running Memory Move gained an outcome.")
        _require_no_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE)
    else:
        raise SequentialTerminalIntegrityError("terminal Memory Move state is invalid.")


def _require_computer_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    operations: SequentialTerminalIntegrityComputerOperations | None,
) -> None:
    if any(
        value is not None
        for value in (facts.selection_event_id, facts.started_event_id, facts.trace_event_id)
    ):
        raise SequentialTerminalIntegrityError("computer fact shape is invalid.")
    intent_event = by_id.get(facts.intent_event_id)
    try:
        intent = SequentialRunComputerExecutionIntent(intent_event.payload)  # type: ignore[union-attr]
    except Exception as exc:
        raise SequentialTerminalIntegrityError("computer intent is invalid.") from exc
    intent_payload = intent.payload
    binding = metadata["binding"]
    computer_binding = binding["computer_binding"]
    if (
        type(intent_event) is not Event
        or intent_event.event_type != SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
        or intent_event.source != SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
        or intent_event.actor_id != metadata["agent_provider_plugin_id"]
        or intent_payload["invocation_id"] != metadata["invocation_id"]
        or intent_payload["job_id"] != delegation.scope.job_id
        or intent_payload["run_id"] != facts.move.run_id
        or intent_payload["move_id"] != facts.move.id
        or intent_payload["move_sequence"] != facts.move.sequence
        or intent_payload["delegation_id"] != delegation.delegation_id
        or intent_payload["delegation_scope_digest"] != delegation.delegation_scope_digest
        or intent_payload["allowance_ordinal"] != move_metadata["allowance_ordinal"]
        or intent_payload["agent_binding_digest"] != metadata["binding_digest"]
        or intent_payload["binding"] != computer_binding
        or intent_payload["physical_resource_lock_id"]
        != computer_binding["physical_resource_lock_id"]
        or intent_payload["plan_commitment"] != metadata["plan_commitment"]
        or intent_payload["computer_output_flow_id"] != binding["computer_output_flow_id"]
        or not computer_intent_matches_immutable_delegation_scope(
            intent_payload=intent_payload,
            metadata=metadata,
            delegation=delegation,
        )
        or intent_payload["allowance_ordinal"] > delegation.allowance_reserved
    ):
        raise SequentialTerminalIntegrityError("computer intent lineage is invalid.")

    operation = facts.computer_operation
    reservation_identity = facts.computer_reservation_identity
    if operations is not None:
        try:
            operation = operations.get_operation(intent_payload["operation_id"])
            reservation_identity = computer_reservation_identity(
                operations.get_physical_resource_reservation(
                    intent_payload["physical_resource_lock_id"]
                )
            )
        except Exception as exc:
            raise SequentialTerminalIntegrityError(
                "computer operation projection is unavailable."
            ) from exc
    if type(operation) is not SequentialRunComputerOperationRecord:
        raise SequentialTerminalIntegrityError("computer operation projection is missing.")
    try:
        intent_operation = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=intent_event.id,
        )
    except Exception as exc:
        raise SequentialTerminalIntegrityError(
            "computer intent operation projection is invalid."
        ) from exc

    terminal_event = None if facts.terminal_event_id is None else by_id.get(facts.terminal_event_id)
    if facts.move.state is MoveState.COMPLETED:
        if terminal_event is None or facts.relation_id is None:
            raise SequentialTerminalIntegrityError("completed computer Move lacks facts.")
        try:
            terminal = SequentialRunComputerExecutionTerminal(terminal_event.payload)
            validate_sequential_run_computer_execution_terminal_intent(
                terminal,
                intent=intent,
                intent_event_id=intent_event.id,
            )
            expected_operation = terminalize_sequential_run_computer_operation(
                intent_operation,
                terminal=terminal,
                terminal_event_id=terminal_event.id,
            )
            validate_sequential_run_computer_terminal_operation(
                terminal,
                operation=operation,
                terminal_event_id=terminal_event.id,
            )
        except Exception as exc:
            raise SequentialTerminalIntegrityError(
                "computer terminal or operation lineage is invalid."
            ) from exc
        if (
            terminal_event.event_type != SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
            or terminal_event.source != SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
            or terminal_event.actor_id != metadata["agent_provider_plugin_id"]
            or not intent_event.sequence < terminal_event.sequence
            or operation != expected_operation
            or reservation_identity
            == (operation.payload["schema_id"], operation.payload["operation_id"])
        ):
            raise SequentialTerminalIntegrityError(
                "computer terminal projection or reservation is invalid."
            )
        participants = sequential_run_computer_execution_relation_participants(
            move_id=facts.move.id,
            intent_event_id=intent_event.id,
            terminal_event_id=terminal_event.id,
        )
        _require_relation(
            relations,
            facts,
            SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
            participants,
        )
        return
    if facts.move.state is not MoveState.RUNNING:
        raise SequentialTerminalIntegrityError("computer Move cannot be a failed tail.")
    if (
        terminal_event is not None
        or facts.relation_id is not None
        or operation != intent_operation
        or operation.state is not SequentialRunComputerOperationState.INTENT_RECORDED
        or reservation_identity
        != (operation.payload["schema_id"], operation.payload["operation_id"])
    ):
        raise SequentialTerminalIntegrityError(
            "running computer Move projection or reservation is invalid."
        )
    _require_no_relation(
        relations,
        facts,
        SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    )


def _require_native_tool_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    expected_job_id: str,
) -> None:
    if facts.move.move_type not in _NATIVE_TOOL_SPECS or any(
        value is not None
        for value in (
            facts.selection_event_id,
            facts.started_event_id,
            facts.terminal_event_id,
        )
    ):
        raise SequentialTerminalIntegrityError("native-tool fact shape is invalid.")
    role, binding_field, capability_name, _field_prefix = _NATIVE_TOOL_SPECS[facts.move.move_type]
    try:
        tool_binding = SequentialNativeToolBinding(metadata["binding"][binding_field])
        intent_event = by_id[facts.intent_event_id]
        intent = sequential_native_tool_intent_payload(intent_event.payload)
    except (KeyError, TypeError, ValueError) as exc:
        raise SequentialTerminalIntegrityError("native-tool intent is invalid.") from exc
    binding = tool_binding.payload
    if (
        intent_event.event_type != SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE
        or intent_event.source != SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE
        or intent_event.actor_id != metadata["agent_provider_plugin_id"]
        or intent["invocation_id"] != metadata["invocation_id"]
        or intent["job_id"] != expected_job_id
        or intent["run_id"] != facts.move.run_id
        or intent["move_id"] != facts.move.id
        or intent["move_role"] != role
        or intent["capability_name"] != capability_name
        or intent["agent_provider_id"] != metadata["agent_provider_id"]
        or intent["agent_provider_plugin_id"] != metadata["agent_provider_plugin_id"]
        or intent["provider_id"] != binding["provider_id"]
        or intent["provider_plugin_id"] != binding["provider_plugin_id"]
        or intent["model_id"] != binding["model_id"]
        or intent["execution_profile"] != metadata["execution_profile"]
        or intent["binding_digest"] != metadata["binding_digest"]
        or intent["role_binding_digest"] != tool_binding.digest
        or intent["authority_scope_schema_id"] != binding["authority_scope_schema_id"]
        or intent["authority_scope_digest"] != binding["authority_scope_digest"]
        or intent["payload_persisted"] is not False
        or intent["response_data_persisted"] is not False
        or move_metadata["move_role"] != role
        or move_metadata["role_binding_digest"] != tool_binding.digest
    ):
        raise SequentialTerminalIntegrityError("native-tool intent lineage is invalid.")

    trace_event = None if facts.trace_event_id is None else by_id.get(facts.trace_event_id)
    parsed_trace = None
    if trace_event is not None:
        try:
            parsed_trace = parse_capability_invocation_trace_payload_union(trace_event.payload)
        except Exception as exc:
            raise SequentialTerminalIntegrityError("native-tool trace is invalid.") from exc
        if (
            trace_event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            or trace_event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            or trace_event.actor_id != metadata["agent_provider_plugin_id"]
            or not intent_event.sequence < trace_event.sequence
            or parsed_trace["schema_version"] != 1
            or parsed_trace["invocation_id"] != facts.move.id
            or parsed_trace["command_name"] != "capability.invoke"
            or parsed_trace["command_origin"] != metadata["initiator"]["command_origin"]
            or parsed_trace["caller_plugin_id"] != metadata["agent_provider_plugin_id"]
            or parsed_trace["capability_name"] != capability_name
            or parsed_trace["requested_provider_id"] != binding["provider_id"]
            or parsed_trace["selected_provider_id"] != binding["provider_id"]
            or parsed_trace["selected_provider_plugin_id"] != binding["provider_plugin_id"]
            or parsed_trace["selected_capability_name"] != capability_name
            or parsed_trace["selected_risk_class"] != "high"
            or parsed_trace["payload_persisted"] is not False
            or parsed_trace["response_data_persisted"] is not False
        ):
            raise SequentialTerminalIntegrityError("native-tool trace lineage is invalid.")

    if facts.move.state is MoveState.COMPLETED:
        if (
            parsed_trace is None
            or facts.relation_id is None
            or parsed_trace["invocation_state"] != "succeeded"
            or any(
                parsed_trace[field] is not None
                for field in (
                    "provider_error_type",
                    "provider_error_reason",
                    "response_error",
                )
            )
        ):
            raise SequentialTerminalIntegrityError("completed native-tool Move lacks facts.")
        _require_relation(
            relations,
            facts,
            SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
            sequential_native_tool_relation_participants(
                move_id=facts.move.id,
                intent_event_id=intent_event.id,
                trace_event_id=trace_event.id,  # type: ignore[union-attr]
            ),
        )
        return
    if facts.move.state is MoveState.FAILED:
        if parsed_trace is None or not _native_failure_trace_is_exact(parsed_trace):
            raise SequentialTerminalIntegrityError("failed native-tool Move lacks its trace.")
        _require_no_relation(relations, facts, SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE)
        return
    if facts.move.state is MoveState.RUNNING:
        if trace_event is not None:
            raise SequentialTerminalIntegrityError("running native-tool Move gained a trace.")
        _require_no_relation(relations, facts, SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE)
        return
    raise SequentialTerminalIntegrityError("native-tool Move state is invalid.")


def _native_failure_trace_is_exact(trace: Mapping[str, Any]) -> bool:
    state = trace["invocation_state"]
    provider_error_type = trace["provider_error_type"]
    provider_error_reason = trace["provider_error_reason"]
    response_error = trace["response_error"]
    if state == "provider_failed":
        return (
            provider_error_type == CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
            and provider_error_reason is not None
            and response_error is None
        )
    if state == "response_invalid":
        return (
            provider_error_type is None
            and provider_error_reason is None
            and response_error == "bound native-tool response invalid"
        )
    return state in {"admission_denied", "unavailable"} and all(
        value is None for value in (provider_error_type, provider_error_reason, response_error)
    )


def _require_model_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    all_events: tuple[Event, ...],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    earlier_moves: tuple[Move, ...],
    expected_job_id: str,
) -> None:
    selection = by_id.get(facts.selection_event_id or "")
    intent = by_id.get(facts.intent_event_id)
    try:
        selection_payload = validate_agent_run_sequential_model_input_selection_payload(
            selection.payload  # type: ignore[union-attr]
        )
        intent_payload = validate_agent_run_sequential_model_inference_intent_payload(
            intent.payload  # type: ignore[union-attr]
        )
    except Exception as exc:
        raise SequentialTerminalIntegrityError("model T1 facts are invalid.") from exc
    binding = metadata["binding"]
    if (
        type(selection) is not Event
        or type(intent) is not Event
        or selection.event_type != SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE
        or selection.source != AGENT_RUN_EVENT_SOURCE
        or selection.actor_id != metadata["agent_provider_plugin_id"]
        or intent.event_type != AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        or intent.source != AGENT_RUN_EVENT_SOURCE
        or intent.actor_id != metadata["agent_provider_plugin_id"]
        or not selection.sequence < intent.sequence
        or not _model_t1_identity(
            selection_payload,
            intent_payload,
            facts,
            metadata,
            expected_job_id=expected_job_id,
        )
        or intent_payload["model_provider_id"] != binding["model_provider_id"]
        or intent_payload["model_provider_plugin_id"] != binding["model_provider_plugin_id"]
        or intent_payload["model_id"] != binding["model_id"]
        or intent_payload["model_authority_scope_digest"] != binding["model_authority_scope_digest"]
        or move_metadata["model_provider_id"] != intent_payload["model_provider_id"]
    ):
        raise SequentialTerminalIntegrityError("model T1 lineage is invalid.")
    recall_id = selection_payload["memory_recall_move_id"]
    if recall_id is not None and not any(
        move.id == recall_id
        and move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        and move.state is MoveState.COMPLETED
        for move in earlier_moves
    ):
        raise SequentialTerminalIntegrityError("model selection cites a non-prior Recall Move.")
    child_id = intent_payload["child_model_invocation_id"]
    started = _matches(all_events, MODEL_INVOCATION_STARTED_EVENT_TYPE, child_id)
    terminals = tuple(
        item
        for item in all_events
        if item.event_type in _MODEL_TERMINAL_EVENT_TYPES
        and item.payload.get("invocation_id") == child_id
    )
    traces = _matches(all_events, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, child_id)
    if len(started) > 1 or len(terminals) > 1 or len(traces) > 1:
        raise SequentialTerminalIntegrityError("model child facts are duplicated.")
    started_event = None if not started else started[0]
    terminal = None if not terminals else terminals[0]
    trace = None if not traces else traces[0]
    if (
        facts.started_event_id != (None if started_event is None else started_event.id)
        or facts.terminal_event_id != (None if terminal is None else terminal.id)
        or facts.trace_event_id != (None if trace is None else trace.id)
    ):
        raise SequentialTerminalIntegrityError("model child evidence changed.")
    _require_model_child_identity(
        started_event,
        terminal,
        trace,
        intent_payload,
        metadata,
        outer_intent_sequence=intent.sequence,
        allow_terminal_without_trace=facts.move.state is MoveState.RUNNING,
    )
    if facts.move.state is MoveState.COMPLETED:
        if None in {
            facts.started_event_id,
            facts.terminal_event_id,
            facts.trace_event_id,
            facts.relation_id,
        }:
            raise SequentialTerminalIntegrityError("completed model Move lacks facts.")
        assert started_event is not None and terminal is not None and trace is not None
        participants = agent_run_model_inference_relation_participants(
            move_id=facts.move.id,
            model_inference_intent_event_id=intent.id,
            model_invocation_started_event_id=started_event.id,
            model_invocation_terminal_event_id=terminal.id,
            model_inference_trace_event_id=trace.id,
        )
        _require_relation(relations, facts, AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE, participants)
    elif facts.move.state in {MoveState.FAILED, MoveState.RUNNING}:
        _require_no_relation(relations, facts, AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE)
    else:
        raise SequentialTerminalIntegrityError("terminal model Move state is invalid.")


def _model_t1_identity(
    selection: Mapping[str, Any],
    intent: Mapping[str, Any],
    facts: SequentialMoveFactEvidence,
    metadata: Mapping[str, Any],
    *,
    expected_job_id: str,
) -> bool:
    return all(
        (
            selection["invocation_id"] == metadata["invocation_id"],
            selection["job_id"] == intent["job_id"] == expected_job_id,
            selection["run_id"] == facts.move.run_id == intent["run_id"],
            selection["move_id"] == facts.move.id == intent["move_id"],
            intent["model_input_selection_event_id"] == facts.selection_event_id,
            intent["initiator"] == metadata["initiator"],
            selection["binding_digest"] == intent["binding_digest"] == metadata["binding_digest"],
            selection["authority_scope_digest"]
            == intent["authority_scope_digest"]
            == metadata["authority_scope_digest"],
            selection["memory_mode"] == metadata["binding"]["memory_mode"],
        )
    )


def _require_model_child_identity(
    started: Event | None,
    terminal: Event | None,
    trace: Event | None,
    intent: Mapping[str, Any],
    metadata: Mapping[str, Any],
    *,
    outer_intent_sequence: int,
    allow_terminal_without_trace: bool = False,
) -> None:
    child_id = intent["child_model_invocation_id"]
    parsed_started = None
    parsed_terminal = None
    parsed_trace = None
    try:
        if started is not None:
            parsed_started = parse_model_invocation_started_payload(started.payload)
        if terminal is not None:
            parsed_terminal = parse_model_invocation_terminal_payload(terminal.payload)
        if trace is not None:
            parsed_trace = parse_capability_invocation_trace_payload_union(trace.payload)
    except Exception as exc:
        raise SequentialTerminalIntegrityError("model child fact payload is invalid.") from exc
    if (
        (trace is not None and terminal is None)
        or (terminal is not None and started is None)
        or (not allow_terminal_without_trace and (terminal is None) != (trace is None))
    ):
        raise SequentialTerminalIntegrityError("model child fact grammar is invalid.")
    binding = metadata["binding"]
    for event, parsed in (
        (started, parsed_started),
        (terminal, parsed_terminal),
        (trace, parsed_trace),
    ):
        if event is None:
            continue
        expected_source = (
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            if event is trace
            else MODEL_INVOCATION_EVENT_SOURCE
        )
        if (
            event.source != expected_source
            or event.actor_id != metadata["agent_provider_plugin_id"]
            or parsed["invocation_id"] != child_id
            or parsed["capability_name"] != MODEL_INFER_CAPABILITY_NAME
            or parsed["selected_provider_id"] != binding["model_provider_id"]
            or parsed["selected_provider_plugin_id"] != binding["model_provider_plugin_id"]
        ):
            raise SequentialTerminalIntegrityError("model child fact lineage is invalid.")
        if event is not trace and parsed["selected_model_id"] != binding["model_id"]:
            raise SequentialTerminalIntegrityError("model child model id changed.")
    if parsed_started is not None and (
        parsed_started["authority_scope_digest"] != binding["model_authority_scope_digest"]
        or parsed_started["command_origin"] != metadata["initiator"]["command_origin"]
    ):
        raise SequentialTerminalIntegrityError("model started authority changed.")
    if parsed_terminal is not None and (
        parsed_terminal["authority_scope_digest"] != binding["model_authority_scope_digest"]
        or {
            "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
            "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        }[parsed_terminal["terminal_state"]]
        != terminal.event_type
    ):
        raise SequentialTerminalIntegrityError("model terminal state changed.")
    if parsed_trace is not None and (
        parsed_trace["requested_provider_id"] != binding["model_provider_id"]
        or parsed_trace["selected_capability_name"] != MODEL_INFER_CAPABILITY_NAME
        or parsed_trace["payload_persisted"] is not False
        or parsed_trace["response_data_persisted"] is not False
    ):
        raise SequentialTerminalIntegrityError("model trace lineage changed.")
    ordered = (
        outer_intent_sequence,
        *(item.sequence for item in (started, terminal, trace) if item is not None),
    )
    if any(later <= earlier for earlier, later in zip(ordered, ordered[1:], strict=False)):
        raise SequentialTerminalIntegrityError("model child facts are out of order.")


def _matches(events: tuple[Event, ...], event_type: str, invocation_id: str) -> tuple[Event, ...]:
    return tuple(
        item
        for item in events
        if item.event_type == event_type and item.payload.get("invocation_id") == invocation_id
    )


def _require_outer_fact_cardinality(
    events: tuple[Event, ...],
    *,
    evidence: tuple[SequentialMoveFactEvidence, ...],
    invocation_id: str,
) -> None:
    expected_memory = {
        item.intent_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
    } | {
        item.terminal_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        and item.terminal_event_id is not None
    }
    actual_memory = {
        item.id
        for item in events
        if item.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
        and item.payload.get("parent_operation_id") == invocation_id
        and item.payload.get("capability_name") == MEMORY_RECALL_CAPABILITY_NAME
    }
    expected_model = {
        fact_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        for fact_id in (item.selection_event_id, item.intent_event_id)
        if fact_id is not None
    }
    actual_model = {
        item.id
        for item in events
        if item.event_type
        in {
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        }
        and item.payload.get("invocation_id") == invocation_id
    }
    expected_computer = {
        fact_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        for fact_id in (item.intent_event_id, item.terminal_event_id)
        if fact_id is not None
    }
    actual_computer = {
        item.id
        for item in events
        if item.event_type
        in {
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
        }
        and item.payload.get("invocation_id") == invocation_id
    }
    native_move_ids = {
        item.move.id for item in evidence if item.move.move_type in _NATIVE_TOOL_SPECS
    }
    expected_native_intents = {
        item.intent_event_id for item in evidence if item.move.move_type in _NATIVE_TOOL_SPECS
    }
    actual_native_intents = {
        item.id
        for item in events
        if item.event_type == SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE
        and item.payload.get("invocation_id") == invocation_id
    }
    expected_native_traces = {
        item.trace_event_id
        for item in evidence
        if item.move.move_type in _NATIVE_TOOL_SPECS and item.trace_event_id is not None
    }
    actual_native_traces = {
        item.id
        for item in events
        if item.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and item.payload.get("invocation_id") in native_move_ids
    }
    if (
        actual_memory != expected_memory
        or actual_model != expected_model
        or actual_computer != expected_computer
        or actual_native_intents != expected_native_intents
        or actual_native_traces != expected_native_traces
    ):
        raise SequentialTerminalIntegrityError("outer Move fact cardinality is invalid.")


def _require_final_delegation_revision(
    delegation: SequentialRunDelegation,
    *,
    completed_computer_count: int,
) -> None:
    if not final_sequential_delegation_revision_is_consistent(
        delegation,
        completed_computer_count=completed_computer_count,
    ):
        raise SequentialTerminalIntegrityError("delegation revision history is inconsistent.")


def _memory_participants(
    facts: SequentialMoveFactEvidence,
    outcome_event_id: str,
) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant("move", RelationTargetType.MOVE, facts.move.id, 1),
        RelationParticipant(
            "memory_recall_intent_event",
            RelationTargetType.EVENT,
            facts.intent_event_id,
            2,
        ),
        RelationParticipant(
            "memory_recall_outcome_event",
            RelationTargetType.EVENT,
            outcome_event_id,
            3,
        ),
    )


def _require_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> None:
    matches = relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=2,
    )
    relation = None if facts.relation_id is None else relations.get_relation(facts.relation_id)
    if (
        type(relation) is not Relation
        or matches != (relation,)
        or relation.relation_type != relation_type
        or relation.schema_version != 1
        or relation.participants != participants
    ):
        raise SequentialTerminalIntegrityError("Move relation is not exact.")


def _require_no_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
) -> None:
    if facts.relation_id is not None or relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=1,
    ):
        raise SequentialTerminalIntegrityError("failed Move gained a relation.")
