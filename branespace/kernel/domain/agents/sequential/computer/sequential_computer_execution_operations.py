"""Durable operation projection and Move relation for ADR-123 computer execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_attempts import (
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerExecutionValidationError,
    _require_provider_outcome,
    _revalidate_intent,
    _revalidate_terminal,
    _time,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    _require_hmac_sha256,
    sequential_run_computer_limits_digest,
    sequential_run_computer_policy_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    exact_object,
    freeze,
    integer,
    schema,
    sha256,
    strict_json_snapshot,
    timestamp,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
    validate_relation_participants,
)

__all__ = (
    "SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE",
    "SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID",
    "SequentialRunComputerOperationRecord",
    "SequentialRunComputerOperationState",
    "create_intent_sequential_run_computer_operation",
    "sequential_run_computer_execution_relation_participants",
    "terminalize_sequential_run_computer_operation",
    "validate_sequential_run_computer_execution_relation_participants",
    "validate_sequential_run_computer_operation_record_payload",
    "validate_sequential_run_computer_terminal_operation",
)

SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID = (
    "computer.execute.operation_record.run_delegated.v1"
)

SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE = "core.move.attempted_computer_execution"

_OPERATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "move_sequence",
        "delegation_id",
        "delegation_scope_digest",
        "allowance_ordinal",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "operation_request_commitment",
        "state",
        "intent_event_id",
        "terminal_event_id",
        "provider_outcome",
        "created_at",
        "updated_at",
    }
)

_RELATION_PARTICIPANT_CONTRACT = (
    ("move", RelationTargetType.MOVE),
    ("computer_execution_intent_event", RelationTargetType.EVENT),
    ("computer_execution_terminal_event", RelationTargetType.EVENT),
)


class SequentialRunComputerOperationState(StrEnum):
    INTENT_RECORDED = "intent_recorded"
    TERMINAL_RECORDED = "terminal_recorded"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerOperationRecord:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_operation_record_payload(self.payload),
        )

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def state(self) -> SequentialRunComputerOperationState:
        return SequentialRunComputerOperationState(self.payload["state"])

    @property
    def provider_outcome(self) -> str | None:
        return self.payload["provider_outcome"]


def sequential_run_computer_execution_relation_participants(
    *,
    move_id: str,
    intent_event_id: str,
    terminal_event_id: str,
) -> tuple[RelationParticipant, ...]:
    target_ids = (
        uuid("move_id", move_id),
        uuid("intent_event_id", intent_event_id),
        uuid("terminal_event_id", terminal_event_id),
    )
    participants = tuple(
        RelationParticipant(
            role=role,
            target_type=target_type,
            target_id=target_id,
            position=position,
        )
        for position, ((role, target_type), target_id) in enumerate(
            zip(_RELATION_PARTICIPANT_CONTRACT, target_ids, strict=True),
            start=1,
        )
    )
    return validate_sequential_run_computer_execution_relation_participants(participants)


def validate_sequential_run_computer_execution_relation_participants(
    participants: Sequence[RelationParticipant],
) -> tuple[RelationParticipant, ...]:
    if isinstance(participants, str | bytes | bytearray) or not isinstance(participants, Sequence):
        raise SequentialRunComputerExecutionValidationError(
            "computer Move relation participants must be a sequence."
        )
    normalized = tuple(participants)
    if len(normalized) != len(_RELATION_PARTICIPANT_CONTRACT):
        raise SequentialRunComputerExecutionValidationError(
            "computer Move relation requires three participants."
        )
    try:
        validate_relation_participants(normalized)
    except BraneValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "computer Move relation is invalid."
        ) from exc
    for position, (participant, (expected_role, expected_target_type)) in enumerate(
        zip(normalized, _RELATION_PARTICIPANT_CONTRACT, strict=True),
        start=1,
    ):
        if (
            participant.position != position
            or participant.role != expected_role
            or participant.target_type is not expected_target_type
        ):
            raise SequentialRunComputerExecutionValidationError(
                "computer Move relation participant contract is invalid."
            )
    return normalized


def create_intent_sequential_run_computer_operation(
    *,
    intent: SequentialRunComputerExecutionIntent,
    intent_event_id: str,
) -> SequentialRunComputerOperationRecord:
    exact_intent = _revalidate_intent(intent)
    uuid("intent_event_id", intent_event_id)
    payload = exact_intent.payload
    return SequentialRunComputerOperationRecord(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": payload["operation_id"],
            "invocation_id": payload["invocation_id"],
            "job_id": payload["job_id"],
            "run_id": payload["run_id"],
            "move_id": payload["move_id"],
            "move_sequence": payload["move_sequence"],
            "delegation_id": payload["delegation_id"],
            "delegation_scope_digest": payload["delegation_scope_digest"],
            "allowance_ordinal": payload["allowance_ordinal"],
            "physical_resource_lock_id": payload["physical_resource_lock_id"],
            "binding_digest": sequential_computer_binding_digest(payload["binding"]),
            "policy_digest": sequential_run_computer_policy_digest(payload["policy"]),
            "limits_digest": sequential_run_computer_limits_digest(payload["limits"]),
            "plan_commitment": payload["plan_commitment"],
            "operation_request_commitment": payload["operation_request_commitment"],
            "state": SequentialRunComputerOperationState.INTENT_RECORDED.value,
            "intent_event_id": intent_event_id,
            "terminal_event_id": None,
            "provider_outcome": None,
            "created_at": payload["recorded_at"],
            "updated_at": payload["recorded_at"],
        }
    )


def terminalize_sequential_run_computer_operation(
    operation: SequentialRunComputerOperationRecord,
    *,
    terminal: SequentialRunComputerExecutionTerminal,
    terminal_event_id: str,
) -> SequentialRunComputerOperationRecord:
    exact_operation = _revalidate_operation(operation)
    exact_terminal = _revalidate_terminal(terminal)
    uuid("terminal_event_id", terminal_event_id)
    if exact_operation.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
        raise SequentialRunComputerExecutionValidationError(
            "computer operation must be intent_recorded."
        )
    _validate_terminal_operation_identity(
        terminal=exact_terminal,
        operation=exact_operation,
    )
    payload = dict(exact_operation.payload)
    payload.update(
        state=SequentialRunComputerOperationState.TERMINAL_RECORDED.value,
        terminal_event_id=terminal_event_id,
        provider_outcome=exact_terminal.provider_outcome,
        updated_at=exact_terminal.payload["recorded_at"],
    )
    return SequentialRunComputerOperationRecord(payload)


def validate_sequential_run_computer_operation_record_payload(value: Any) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "run-delegated computer operation"),
        _OPERATION_FIELDS,
        "run-delegated computer operation",
    )
    schema(payload, SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID)
    for field_name in (
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "delegation_id",
        "intent_event_id",
    ):
        uuid(field_name, payload[field_name])
    integer("move_sequence", payload["move_sequence"], minimum=1)
    integer("allowance_ordinal", payload["allowance_ordinal"], minimum=1, maximum=MAX_EXACT_INTEGER)
    for field_name in (
        "delegation_scope_digest",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, payload[field_name])
    _require_hmac_sha256("plan_commitment", payload["plan_commitment"])
    _require_hmac_sha256("operation_request_commitment", payload["operation_request_commitment"])
    try:
        state = SequentialRunComputerOperationState(payload["state"])
    except (TypeError, ValueError) as exc:
        raise SequentialRunComputerExecutionValidationError(
            "computer operation state is unsupported."
        ) from exc
    created_at = timestamp("created_at", payload["created_at"])
    updated_at = timestamp("updated_at", payload["updated_at"])
    if _time(updated_at) < _time(created_at):
        raise SequentialRunComputerExecutionValidationError(
            "operation updated_at cannot precede created_at."
        )
    terminal_event_id = payload["terminal_event_id"]
    provider_outcome = payload["provider_outcome"]
    if state is SequentialRunComputerOperationState.INTENT_RECORDED:
        if (
            terminal_event_id is not None
            or provider_outcome is not None
            or updated_at != created_at
        ):
            raise SequentialRunComputerExecutionValidationError(
                "intent-recorded operation terminal grammar is invalid."
            )
    else:
        uuid("terminal_event_id", terminal_event_id)
        _require_provider_outcome(provider_outcome)
    return freeze(payload)


def validate_sequential_run_computer_terminal_operation(
    terminal: SequentialRunComputerExecutionTerminal,
    *,
    operation: SequentialRunComputerOperationRecord,
    terminal_event_id: str,
) -> None:
    exact_terminal = _revalidate_terminal(terminal)
    exact_operation = _revalidate_operation(operation)
    uuid("terminal_event_id", terminal_event_id)
    if exact_operation.state is not SequentialRunComputerOperationState.TERMINAL_RECORDED:
        raise SequentialRunComputerExecutionValidationError(
            "terminal fact requires a terminal-recorded operation."
        )
    _validate_terminal_operation_identity(
        terminal=exact_terminal,
        operation=exact_operation,
    )
    if (
        exact_operation.payload["terminal_event_id"] != terminal_event_id
        or exact_operation.provider_outcome != exact_terminal.provider_outcome
        or exact_operation.payload["updated_at"] != exact_terminal.payload["recorded_at"]
    ):
        raise SequentialRunComputerExecutionValidationError(
            "computer operation does not match its terminal event."
        )


def _validate_terminal_operation_identity(
    *,
    terminal: SequentialRunComputerExecutionTerminal,
    operation: SequentialRunComputerOperationRecord,
) -> None:
    terminal_payload = terminal.payload
    operation_payload = operation.payload
    common_fields = (
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "move_sequence",
        "delegation_id",
        "delegation_scope_digest",
        "allowance_ordinal",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "operation_request_commitment",
        "intent_event_id",
    )
    if any(terminal_payload[field] != operation_payload[field] for field in common_fields):
        raise SequentialRunComputerExecutionValidationError(
            "computer terminal does not match its operation projection."
        )


def _revalidate_operation(value: Any) -> SequentialRunComputerOperationRecord:
    if type(value) is not SequentialRunComputerOperationRecord:
        raise SequentialRunComputerExecutionValidationError(
            "operation must be an exact SequentialRunComputerOperationRecord."
        )
    snapshot = SequentialRunComputerOperationRecord(value.payload)
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("computer operation is invalid.")
    return value
