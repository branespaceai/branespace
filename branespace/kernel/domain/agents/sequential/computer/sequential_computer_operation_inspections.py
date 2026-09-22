"""Closed metadata-only inspection for ADR-123 computer operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, final

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    _require_hmac_sha256,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_operations import (
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    enum,
    exact_object,
    freeze,
    integer,
    literal,
    optional_uuid,
    schema,
    sha256,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID = (
    "computer.execute.operation_inspection.run_delegated.v1"
)

_INSPECTION_FIELDS = frozenset(
    {"schema_id", "schema_version", "operation_id", "validation_state", "reason_code", "record"}
)
_RECORD_FIELDS = frozenset(
    {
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
        "resource_quarantined",
    }
)


@final
@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerOperationInspection:
    """One exact null-or-canonical operation inspection envelope."""

    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_operation_inspection_payload(self.payload),
        )

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def validation_state(self) -> str:
        return self.payload["validation_state"]

    @property
    def reason_code(self) -> str | None:
        return self.payload["reason_code"]

    @property
    def record(self) -> Mapping[str, Any] | None:
        return self.payload["record"]

    def to_payload(self) -> Mapping[str, Any]:
        return self.payload

    def __repr__(self) -> str:
        return "<SequentialRunComputerOperationInspection>"


def sequential_run_computer_operation_inspection_record(
    operation: SequentialRunComputerOperationRecord,
) -> Mapping[str, Any]:
    if type(operation) is not SequentialRunComputerOperationRecord:
        raise AgentRunSequentialContractValidationError(
            "operation inspection requires an exact operation record."
        )
    payload = operation.payload
    return _validate_record(
        {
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
            "binding_digest": payload["binding_digest"],
            "policy_digest": payload["policy_digest"],
            "limits_digest": payload["limits_digest"],
            "plan_commitment": payload["plan_commitment"],
            "operation_request_commitment": payload["operation_request_commitment"],
            "state": payload["state"],
            "intent_event_id": payload["intent_event_id"],
            "terminal_event_id": payload["terminal_event_id"],
            "provider_outcome": payload["provider_outcome"],
            "resource_quarantined": (
                operation.state is SequentialRunComputerOperationState.INTENT_RECORDED
            ),
        }
    )


def validate_sequential_run_computer_operation_inspection_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(
        strict_json_snapshot(payload, "run-delegated operation inspection"),
        _INSPECTION_FIELDS,
        "run-delegated operation inspection",
    )
    schema(value, SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID)
    requested_operation_id = uuid("operation_id", value["operation_id"])
    validation_state = enum(
        "validation_state",
        value["validation_state"],
        {"valid", "incomplete", "invalid", "unavailable"},
    )
    record = value["record"]
    if validation_state in {"invalid", "unavailable"}:
        if record is not None:
            raise AgentRunSequentialContractValidationError(
                "invalid or unavailable operation inspection must have a null record."
            )
        literal(
            "reason_code",
            value["reason_code"],
            "structural_invalid" if validation_state == "invalid" else "inspection_unavailable",
        )
        return freeze(value)
    if record is None:
        raise AgentRunSequentialContractValidationError(
            "canonical operation inspection must contain a record."
        )
    normalized = _validate_record(record)
    if normalized["operation_id"] != requested_operation_id:
        raise AgentRunSequentialContractValidationError(
            "operation inspection record does not match the requested operation."
        )
    if normalized["state"] == SequentialRunComputerOperationState.TERMINAL_RECORDED.value:
        literal("validation_state", validation_state, "valid")
        if value["reason_code"] is not None:
            raise AgentRunSequentialContractValidationError(
                "terminal operation inspection reason_code must be null."
            )
    else:
        literal("validation_state", validation_state, "incomplete")
        enum(
            "reason_code",
            value["reason_code"],
            {"operation_in_progress", "operation_outcome_unknown"},
        )
    value["record"] = normalized
    return freeze(value)


def _validate_record(payload: Any) -> Mapping[str, Any]:
    value = exact_object(
        strict_json_snapshot(payload, "run-delegated operation inspection record"),
        _RECORD_FIELDS,
        "run-delegated operation inspection record",
    )
    for field_name in (
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "delegation_id",
        "intent_event_id",
    ):
        uuid(field_name, value[field_name])
    integer("move_sequence", value["move_sequence"], minimum=1)
    integer("allowance_ordinal", value["allowance_ordinal"], minimum=1, maximum=MAX_EXACT_INTEGER)
    for field_name in (
        "delegation_scope_digest",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, value[field_name])
    _require_hmac_sha256("plan_commitment", value["plan_commitment"])
    _require_hmac_sha256(
        "operation_request_commitment",
        value["operation_request_commitment"],
    )
    state = enum(
        "state",
        value["state"],
        {
            SequentialRunComputerOperationState.INTENT_RECORDED.value,
            SequentialRunComputerOperationState.TERMINAL_RECORDED.value,
        },
    )
    terminal_event_id = optional_uuid("terminal_event_id", value["terminal_event_id"])
    provider_outcome = value["provider_outcome"]
    if type(value["resource_quarantined"]) is not bool:
        raise AgentRunSequentialContractValidationError("resource_quarantined must be a Boolean.")
    if state == SequentialRunComputerOperationState.INTENT_RECORDED.value:
        if (
            terminal_event_id is not None
            or provider_outcome is not None
            or value["resource_quarantined"] is not True
        ):
            raise AgentRunSequentialContractValidationError(
                "intent operation inspection terminal grammar is invalid."
            )
    else:
        if terminal_event_id is None:
            raise AgentRunSequentialContractValidationError(
                "terminal operation inspection lacks a terminal event."
            )
        enum("provider_outcome", provider_outcome, COMPUTER_EXECUTION_PROVIDER_OUTCOMES)
        if value["resource_quarantined"] is not False:
            raise AgentRunSequentialContractValidationError(
                "terminal operation inspection cannot be quarantined."
            )
    return freeze(value)
