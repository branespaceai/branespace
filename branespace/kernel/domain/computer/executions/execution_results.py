from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    _require_operation_state,
    parse_computer_execution_operation_record,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    computer_supervised_authority_digest,
    parse_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    _REASON_CODE_PATTERN,
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID,
    ComputerExecutionDirectResultState,
    ComputerExecutionDuplicateState,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
    _parse_enum,
    _require_enum,
    _require_exact_contract_id,
    _require_exact_json_tree,
    _require_exact_object,
    _require_exact_type,
    _require_literal,
    _require_optional_uuid,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _timestamp_value,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    computer_execution_binding_digest,
    parse_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceQuarantine:
    schema_id: str
    physical_resource_lock_id: str
    operation_id: str
    intent_event_id: str
    reason: str
    since: str

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID)
        _require_sha256("physical_resource_lock_id", self.physical_resource_lock_id)
        _require_uuid("operation_id", self.operation_id)
        _require_uuid("intent_event_id", self.intent_event_id)
        _require_literal("reason", self.reason, "intent_without_terminal")
        _require_timestamp("since", self.since)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "physical_resource_lock_id": self.physical_resource_lock_id,
            "operation_id": self.operation_id,
            "intent_event_id": self.intent_event_id,
            "reason": self.reason,
            "since": self.since,
        }


def computer_resource_quarantine_for_operation(
    operation: ComputerExecutionOperationRecord,
) -> ComputerResourceQuarantine:
    _require_operation_state(operation, ComputerExecutionOperationState.INTENT_RECORDED)
    return ComputerResourceQuarantine(
        schema_id=COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID,
        physical_resource_lock_id=operation.physical_resource_lock_id,
        operation_id=operation.operation_id,
        intent_event_id=operation.intent_event_id,
        reason="intent_without_terminal",
        since=operation.created_at,
    )


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionOperationInspection:
    schema_id: str
    operation: ComputerExecutionOperationRecord
    authority: ComputerSupervisedAuthority
    binding: ComputerExecutionBinding
    policy: ComputerExecutionDirectPolicy
    limits: ComputerExecutionLimits
    quarantine: ComputerResourceQuarantine | None
    terminal_present: bool

    def __post_init__(self) -> None:
        _require_literal(
            "schema_id",
            self.schema_id,
            COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
        )
        _require_exact_type("operation", self.operation, ComputerExecutionOperationRecord)
        _require_exact_type("authority", self.authority, ComputerSupervisedAuthority)
        _require_exact_type("binding", self.binding, ComputerExecutionBinding)
        _require_exact_type("policy", self.policy, ComputerExecutionDirectPolicy)
        _require_exact_type("limits", self.limits, ComputerExecutionLimits)
        if self.quarantine is not None:
            _require_exact_type("quarantine", self.quarantine, ComputerResourceQuarantine)
        if type(self.terminal_present) is not bool:
            raise ComputerExecutionSupervisionValidationError("terminal_present must be a Boolean.")
        _validate_operation_inspection(self)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "operation": self.operation.to_payload(),
            "authority": self.authority.to_payload(),
            "binding": dict(to_json_compatible(self.binding.payload)),
            "policy": dict(to_json_compatible(self.policy.payload)),
            "limits": dict(to_json_compatible(self.limits.payload)),
            "quarantine": None if self.quarantine is None else self.quarantine.to_payload(),
            "terminal_present": self.terminal_present,
        }


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionDirectResult:
    schema_id: str
    state: ComputerExecutionDirectResultState
    challenge_id: str | None
    operation_id: str | None
    reason_code: str | None
    resource_quarantined: bool
    duplicate_state: ComputerExecutionDuplicateState | None
    provider_response: ComputerExecutionResponse | None

    def __post_init__(self) -> None:
        _require_literal("schema_id", self.schema_id, COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID)
        _require_enum("state", self.state, ComputerExecutionDirectResultState)
        _require_optional_uuid("challenge_id", self.challenge_id)
        _require_optional_uuid("operation_id", self.operation_id)
        if self.reason_code is not None and (
            type(self.reason_code) is not str
            or len(self.reason_code) > 64
            or _REASON_CODE_PATTERN.fullmatch(self.reason_code) is None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "reason_code must be a bounded lowercase diagnostic code."
            )
        if type(self.resource_quarantined) is not bool:
            raise ComputerExecutionSupervisionValidationError(
                "resource_quarantined must be a Boolean."
            )
        if self.duplicate_state is not None:
            _require_enum("duplicate_state", self.duplicate_state, ComputerExecutionDuplicateState)
        if self.provider_response is not None:
            _require_exact_type(
                "provider_response", self.provider_response, ComputerExecutionResponse
            )
        _validate_direct_result_shape(self)

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "state": self.state.value,
            "challenge_id": self.challenge_id,
            "operation_id": self.operation_id,
            "reason_code": self.reason_code,
            "resource_quarantined": self.resource_quarantined,
            "duplicate_state": None if self.duplicate_state is None else self.duplicate_state.value,
            "provider_response": (
                None
                if self.provider_response is None
                else dict(to_json_compatible(self.provider_response.payload))
            ),
        }


def parse_computer_resource_quarantine(value: object) -> ComputerResourceQuarantine:
    fields = {
        "schema_id",
        "physical_resource_lock_id",
        "operation_id",
        "intent_event_id",
        "reason",
        "since",
    }
    payload = _require_exact_object(value, fields, "computer resource quarantine")
    return ComputerResourceQuarantine(**payload)


def revalidate_computer_resource_quarantine(
    value: object,
) -> ComputerResourceQuarantine:
    _require_exact_type("quarantine", value, ComputerResourceQuarantine)
    snapshot = parse_computer_resource_quarantine(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer resource quarantine failed exact revalidation."
        )
    return value


def parse_computer_execution_operation_inspection(
    value: object,
) -> ComputerExecutionOperationInspection:
    fields = {
        "schema_id",
        "operation",
        "authority",
        "binding",
        "policy",
        "limits",
        "quarantine",
        "terminal_present",
    }
    payload = _require_exact_object(value, fields, "computer execution inspection")
    quarantine_payload = payload["quarantine"]
    try:
        binding = parse_computer_execution_binding(payload["binding"])
        policy = parse_computer_execution_direct_policy(payload["policy"])
        limits = parse_computer_execution_limits(
            payload["limits"],
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution inspection contains invalid resource provenance."
        ) from exc
    return ComputerExecutionOperationInspection(
        schema_id=payload["schema_id"],
        operation=parse_computer_execution_operation_record(payload["operation"]),
        authority=parse_computer_supervised_authority(payload["authority"]),
        binding=binding,
        policy=policy,
        limits=limits,
        quarantine=(
            None
            if quarantine_payload is None
            else parse_computer_resource_quarantine(quarantine_payload)
        ),
        terminal_present=payload["terminal_present"],
    )


def revalidate_computer_execution_operation_inspection(
    value: object,
) -> ComputerExecutionOperationInspection:
    _require_exact_type("inspection", value, ComputerExecutionOperationInspection)
    snapshot = parse_computer_execution_operation_inspection(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution inspection failed exact revalidation."
        )
    return value


def parse_computer_execution_direct_result(
    value: object,
    *,
    contract_id: str,
) -> ComputerExecutionDirectResult:
    _require_exact_contract_id(contract_id)
    fields = {
        "schema_id",
        "state",
        "challenge_id",
        "operation_id",
        "reason_code",
        "resource_quarantined",
        "duplicate_state",
        "provider_response",
    }
    payload = _require_exact_object(value, fields, "computer execution direct result")
    duplicate_state = payload["duplicate_state"]
    provider_response = payload["provider_response"]
    if provider_response is not None:
        _require_exact_json_tree(provider_response, "provider_response")
    return ComputerExecutionDirectResult(
        schema_id=payload["schema_id"],
        state=_parse_enum("state", payload["state"], ComputerExecutionDirectResultState),
        challenge_id=payload["challenge_id"],
        operation_id=payload["operation_id"],
        reason_code=payload["reason_code"],
        resource_quarantined=payload["resource_quarantined"],
        duplicate_state=(
            None
            if duplicate_state is None
            else _parse_enum(
                "duplicate_state",
                duplicate_state,
                ComputerExecutionDuplicateState,
            )
        ),
        provider_response=(
            None
            if provider_response is None
            else ComputerExecutionResponse.from_payload(
                provider_response,
                contract_id=contract_id,
            )
        ),
    )


def revalidate_computer_execution_direct_result(
    value: object,
) -> ComputerExecutionDirectResult:
    _require_exact_type("result", value, ComputerExecutionDirectResult)
    contract_id = None if value.provider_response is None else value.provider_response.contract_id
    if contract_id is None:
        # Metadata-only states have no provider contract. Revalidation can still
        # prove their exact shape without inventing one.
        payload = value.to_payload()
        payload["provider_response"] = None
        snapshot = ComputerExecutionDirectResult(
            schema_id=payload["schema_id"],
            state=_parse_enum("state", payload["state"], ComputerExecutionDirectResultState),
            challenge_id=payload["challenge_id"],
            operation_id=payload["operation_id"],
            reason_code=payload["reason_code"],
            resource_quarantined=payload["resource_quarantined"],
            duplicate_state=(
                None
                if payload["duplicate_state"] is None
                else _parse_enum(
                    "duplicate_state",
                    payload["duplicate_state"],
                    ComputerExecutionDuplicateState,
                )
            ),
            provider_response=None,
        )
    else:
        snapshot = parse_computer_execution_direct_result(
            value.to_payload(),
            contract_id=contract_id,
        )
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution direct result failed exact revalidation."
        )
    return value


def _validate_operation_inspection(inspection: ComputerExecutionOperationInspection) -> None:
    operation = inspection.operation
    authority = inspection.authority
    binding = inspection.binding
    policy = inspection.policy
    limits = inspection.limits

    try:
        revalidate_computer_execution_limits(
            limits,
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionSupervisionValidationError(
            "inspection limits do not match the bound platform."
        ) from exc

    if authority.authority_digest != computer_supervised_authority_digest(authority):
        raise ComputerExecutionSupervisionValidationError("inspection authority digest is invalid.")
    if binding.digest != computer_execution_binding_digest(binding):
        raise ComputerExecutionSupervisionValidationError("inspection binding digest is invalid.")
    if policy.digest != computer_execution_policy_digest(policy):
        raise ComputerExecutionSupervisionValidationError("inspection policy digest is invalid.")
    if limits.digest != computer_execution_limits_digest(limits):
        raise ComputerExecutionSupervisionValidationError("inspection limits digest is invalid.")

    authority_operation_pairs = (
        (operation.authority_id, authority.authority_id),
        (operation.authority_digest, authority.authority_digest),
        (operation.operation_id, authority.operation_id),
        (operation.challenge_id, authority.challenge_id),
        (operation.actor_id, authority.actor_id),
        (operation.command_origin, authority.command_origin),
        (operation.authority_scope, authority.authority_scope),
        (operation.binding_digest, authority.binding_digest),
        (operation.policy_digest, authority.policy_digest),
        (operation.limits_digest, authority.limits_digest),
        (operation.plan_commitment, authority.plan_commitment),
    )
    if any(left != right for left, right in authority_operation_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection operation and authority do not cross-link."
        )
    if _timestamp_value(operation.created_at) < _timestamp_value(authority.consumed_at):
        raise ComputerExecutionSupervisionValidationError(
            "inspection operation predates authority consumption."
        )

    binding_payload = binding.payload
    policy_payload = policy.payload
    binding_pairs = (
        (operation.binding_digest, binding.digest),
        (operation.policy_digest, binding_payload["policy_digest"]),
        (operation.limits_digest, binding_payload["limits_digest"]),
        (operation.physical_resource_lock_id, binding_payload["physical_resource_lock_id"]),
        (authority.host_generation_id, binding_payload["host_generation_id"]),
    )
    if any(left != right for left, right in binding_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection binding references do not cross-link."
        )
    if operation.policy_digest != policy.digest or operation.limits_digest != limits.digest:
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy or limits references do not cross-link."
        )
    if policy_payload["limits_digest"] != limits.digest:
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy does not bind the returned limits."
        )
    if operation.command_origin not in policy_payload["allowed_origins"]:
        raise ComputerExecutionSupervisionValidationError(
            "operation origin is outside the returned policy."
        )
    policy_authority_pairs = (
        (operation.profile_id, policy_payload["profile_id"]),
        (operation.actor_id, policy_payload["actor_id"]),
        (authority.presenter_id, policy_payload["presenter_id"]),
        (authority.approval_method, policy_payload["approval_method"]),
    )
    if any(left != right for left, right in policy_authority_pairs):
        raise ComputerExecutionSupervisionValidationError(
            "inspection policy authority references do not cross-link."
        )

    if inspection.terminal_present:
        if (
            operation.state is not ComputerExecutionOperationState.TERMINAL_RECORDED
            or operation.terminal_event_id is None
            or inspection.quarantine is not None
        ):
            raise ComputerExecutionSupervisionValidationError(
                "terminal inspection shape is invalid."
            )
        return

    quarantine = inspection.quarantine
    if (
        operation.state is not ComputerExecutionOperationState.INTENT_RECORDED
        or operation.terminal_event_id is not None
        or quarantine is None
    ):
        raise ComputerExecutionSupervisionValidationError(
            "unterminated inspection shape is invalid."
        )
    if (
        quarantine.operation_id != operation.operation_id
        or quarantine.intent_event_id != operation.intent_event_id
        or quarantine.physical_resource_lock_id != operation.physical_resource_lock_id
        or quarantine.since != operation.created_at
    ):
        raise ComputerExecutionSupervisionValidationError(
            "inspection quarantine does not cross-link to the operation."
        )


def _validate_direct_result_shape(result: ComputerExecutionDirectResult) -> None:
    operation_required = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        ComputerExecutionDirectResultState.SUCCEEDED,
    }
    if result.state in operation_required and result.operation_id is None:
        raise ComputerExecutionSupervisionValidationError("result state requires an operation_id.")

    expected_duplicate = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS: (
            ComputerExecutionDuplicateState.IN_PROGRESS
        ),
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED: (
            ComputerExecutionDuplicateState.COMPLETED
        ),
    }.get(result.state)
    if result.duplicate_state is not expected_duplicate:
        raise ComputerExecutionSupervisionValidationError("result duplicate_state is incoherent.")

    if result.state is ComputerExecutionDirectResultState.SUCCEEDED:
        if result.provider_response is None:
            raise ComputerExecutionSupervisionValidationError(
                "succeeded requires a provider response."
            )
    elif result.provider_response is not None:
        raise ComputerExecutionSupervisionValidationError(
            "only succeeded may carry a provider response."
        )

    quarantined_states = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
    }
    if result.resource_quarantined is not (result.state in quarantined_states):
        raise ComputerExecutionSupervisionValidationError(
            "resource_quarantined is incoherent with the result state."
        )
