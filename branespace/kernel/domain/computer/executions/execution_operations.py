from __future__ import annotations

import hmac
from dataclasses import (
    dataclass,
    replace,
)
from typing import Any

from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    _require_challenge_state,
    _validate_challenge_authority_link,
    computer_execution_http_idempotency_request_digest,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedChallengeState,
    _parse_enum,
    _require_authority_scope,
    _require_enum,
    _require_exact_object,
    _require_exact_type,
    _require_literal,
    _require_optional_uuid,
    _require_origin,
    _require_plan_commitment,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _timestamp_value,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
)


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionOperationRecord:
    schema_id: str
    operation_id: str
    profile_id: str
    state: ComputerExecutionOperationState
    actor_id: str
    command_name: str
    command_origin: str
    authority_scope: str
    challenge_id: str
    authority_id: str
    authority_digest: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    plan_commitment: str
    physical_resource_lock_id: str
    request_schema_id: str
    warning_id: str
    http_idempotency_request_digest: str | None
    intent_event_id: str
    terminal_event_id: str | None
    provider_outcome: str | None
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        _require_literal(
            "schema_id",
            self.schema_id,
            COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        )
        _require_uuid("operation_id", self.operation_id)
        _require_literal("profile_id", self.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
        _require_enum("state", self.state, ComputerExecutionOperationState)
        _require_literal("actor_id", self.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
        _require_literal("command_name", self.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
        _require_origin(self.command_origin)
        _require_authority_scope(self.authority_scope)
        for field_name in ("challenge_id", "authority_id", "intent_event_id"):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in (
            "authority_digest",
            "binding_digest",
            "policy_digest",
            "limits_digest",
            "physical_resource_lock_id",
        ):
            _require_sha256(field_name, getattr(self, field_name))
        _require_plan_commitment(self.plan_commitment)
        _require_literal(
            "request_schema_id", self.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID
        )
        _require_literal("warning_id", self.warning_id, COMPUTER_EXECUTION_WARNING_ID)
        if self.command_origin == "local.cli":
            if self.http_idempotency_request_digest is not None:
                raise ComputerExecutionSupervisionValidationError(
                    "CLI operations cannot carry an HTTP idempotency request digest."
                )
        else:
            digest = _require_sha256(
                "http_idempotency_request_digest",
                self.http_idempotency_request_digest,
            )
            expected_digest = computer_execution_http_idempotency_request_digest(
                binding_digest=self.binding_digest,
                challenge_id=self.challenge_id,
                plan_commitment=self.plan_commitment,
                request_schema_id=self.request_schema_id,
                authority_scope=self.authority_scope,
            )
            if not hmac.compare_digest(digest, expected_digest):
                raise ComputerExecutionSupervisionValidationError(
                    "HTTP idempotency request digest does not match the operation."
                )
        _require_optional_uuid("terminal_event_id", self.terminal_event_id)
        if self.provider_outcome is not None and (
            type(self.provider_outcome) is not str
            or self.provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
        ):
            raise ComputerExecutionSupervisionValidationError("provider_outcome is unsupported.")
        created = _require_timestamp("created_at", self.created_at)
        updated = _require_timestamp("updated_at", self.updated_at)
        if updated < created:
            raise ComputerExecutionSupervisionValidationError(
                "updated_at must not precede created_at."
            )
        if self.state is ComputerExecutionOperationState.INTENT_RECORDED:
            if self.terminal_event_id is not None or self.provider_outcome is not None:
                raise ComputerExecutionSupervisionValidationError(
                    "intent-recorded operations cannot carry terminal fields."
                )
            if self.updated_at != self.created_at:
                raise ComputerExecutionSupervisionValidationError(
                    "an intent-recorded operation must retain its creation timestamp."
                )
        elif self.terminal_event_id is None or self.provider_outcome is None:
            raise ComputerExecutionSupervisionValidationError(
                "terminal-recorded operations require terminal identity and outcome."
            )

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "operation_id": self.operation_id,
            "profile_id": self.profile_id,
            "state": self.state.value,
            "actor_id": self.actor_id,
            "command_name": self.command_name,
            "command_origin": self.command_origin,
            "authority_scope": self.authority_scope,
            "challenge_id": self.challenge_id,
            "authority_id": self.authority_id,
            "authority_digest": self.authority_digest,
            "binding_digest": self.binding_digest,
            "policy_digest": self.policy_digest,
            "limits_digest": self.limits_digest,
            "plan_commitment": self.plan_commitment,
            "physical_resource_lock_id": self.physical_resource_lock_id,
            "request_schema_id": self.request_schema_id,
            "warning_id": self.warning_id,
            "http_idempotency_request_digest": self.http_idempotency_request_digest,
            "intent_event_id": self.intent_event_id,
            "terminal_event_id": self.terminal_event_id,
            "provider_outcome": self.provider_outcome,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# The shorter name is the domain-facing operation identity; both names denote
# the same exact type rather than two interoperable record shapes.
ComputerExecutionOperation = ComputerExecutionOperationRecord


def create_intent_computer_execution_operation(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    intent_event_id: str,
    http_idempotency_request_digest: str | None,
    recorded_at: str,
) -> ComputerExecutionOperationRecord:
    _require_challenge_state(challenge, ComputerSupervisedChallengeState.CONSUMED)
    _require_exact_type("authority", authority, ComputerSupervisedAuthority)
    _validate_challenge_authority_link(challenge, authority)
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp_value(authority.consumed_at):
        raise ComputerExecutionSupervisionValidationError(
            "intent recorded_at must not precede authority consumption."
        )
    assert challenge.operation_id is not None
    return ComputerExecutionOperationRecord(
        schema_id=COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        operation_id=challenge.operation_id,
        profile_id=challenge.profile_id,
        state=ComputerExecutionOperationState.INTENT_RECORDED,
        actor_id=challenge.actor_id,
        command_name=challenge.command_name,
        command_origin=challenge.command_origin,
        authority_scope=challenge.authority_scope,
        challenge_id=challenge.challenge_id,
        authority_id=authority.authority_id,
        authority_digest=authority.authority_digest,
        binding_digest=challenge.binding_digest,
        policy_digest=challenge.policy_digest,
        limits_digest=challenge.limits_digest,
        plan_commitment=challenge.plan_commitment,
        physical_resource_lock_id=challenge.physical_resource_lock_id,
        request_schema_id=challenge.request_schema_id,
        warning_id=challenge.warning_id,
        http_idempotency_request_digest=http_idempotency_request_digest,
        intent_event_id=intent_event_id,
        terminal_event_id=None,
        provider_outcome=None,
        created_at=recorded_at,
        updated_at=recorded_at,
    )


def terminalize_computer_execution_operation(
    operation: ComputerExecutionOperationRecord,
    *,
    terminal_event_id: str,
    provider_outcome: str,
    recorded_at: str,
) -> ComputerExecutionOperationRecord:
    _require_operation_state(operation, ComputerExecutionOperationState.INTENT_RECORDED)
    _require_uuid("terminal_event_id", terminal_event_id)
    if (
        type(provider_outcome) is not str
        or provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
    ):
        raise ComputerExecutionSupervisionValidationError("provider_outcome is unsupported.")
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp_value(operation.updated_at):
        raise ComputerExecutionSupervisionValidationError(
            "terminal recorded_at must not precede the operation timestamp."
        )
    return replace(
        operation,
        state=ComputerExecutionOperationState.TERMINAL_RECORDED,
        terminal_event_id=terminal_event_id,
        provider_outcome=provider_outcome,
        updated_at=recorded_at,
    )


def parse_computer_execution_operation_record(
    value: object,
) -> ComputerExecutionOperationRecord:
    fields = {
        "schema_id",
        "operation_id",
        "profile_id",
        "state",
        "actor_id",
        "command_name",
        "command_origin",
        "authority_scope",
        "challenge_id",
        "authority_id",
        "authority_digest",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "physical_resource_lock_id",
        "request_schema_id",
        "warning_id",
        "http_idempotency_request_digest",
        "intent_event_id",
        "terminal_event_id",
        "provider_outcome",
        "created_at",
        "updated_at",
    }
    payload = _require_exact_object(value, fields, "computer execution operation")
    return ComputerExecutionOperationRecord(
        **{key: payload[key] for key in fields if key != "state"},
        state=_parse_enum("state", payload["state"], ComputerExecutionOperationState),
    )


def revalidate_computer_execution_operation_record(
    value: object,
) -> ComputerExecutionOperationRecord:
    _require_exact_type("operation", value, ComputerExecutionOperationRecord)
    snapshot = parse_computer_execution_operation_record(value.to_payload())
    if snapshot != value:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution operation failed exact revalidation."
        )
    return value


def _require_operation_state(
    operation: ComputerExecutionOperationRecord,
    expected: ComputerExecutionOperationState,
) -> None:
    _require_exact_type("operation", operation, ComputerExecutionOperationRecord)
    if operation.state is not expected:
        raise ComputerExecutionSupervisionValidationError(f"operation must be {expected.value}.")
