from __future__ import annotations

import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionOperationRecord,
    ComputerExecutionOperationState,
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeState,
    computer_execution_http_idempotency_request_digest,
    revalidate_computer_execution_operation_record,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer_resource_bindings import (
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerResourceBindingValidationError,
    computer_execution_binding_digest,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    parse_computer_execution_binding,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
    revalidate_computer_execution_binding,
    revalidate_computer_execution_direct_policy,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE,
    COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE,
    COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTION_OUTCOME_CANCELLED,
    COMPUTER_EXECUTION_OUTCOME_COMPLETED,
    COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
    COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
    COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED,
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
    ComputerExecutionContractValidationError,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible

COMPUTER_EXECUTION_EVENT_SOURCE = "kernel.computer.execution"
COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE = "kernel.computer.execution.intent_recorded"
COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE = "kernel.computer.execution.terminal_recorded"

COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID = "computer.execute.intent.v1"
COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID = "computer.execute.terminal.v1"

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_UTC_TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    re.ASCII,
)

_INTENT_FIELDS = frozenset(
    {
        "schema_id",
        "operation_id",
        "profile_id",
        "command_name",
        "actor_id",
        "command_origin",
        "authority_scope",
        "challenge_id",
        "authority_id",
        "authority_digest",
        "binding",
        "policy",
        "limits",
        "plan_commitment",
        "physical_resource_lock_id",
        "request_schema_id",
        "warning_id",
        "http_idempotency_request_digest",
        "request_content_persisted",
        "response_content_persisted",
        "recorded_at",
    }
)

_TERMINAL_FIELDS = frozenset(
    {
        "schema_id",
        "operation_id",
        "intent_event_id",
        "authority_id",
        "authority_digest",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "provider_outcome",
        "streams_present",
        "termination_kind",
        "termination_code",
        "stdout_retained_byte_count",
        "stdout_complete",
        "stderr_retained_byte_count",
        "stderr_complete",
        "request_content_persisted",
        "response_content_persisted",
        "recorded_at",
    }
)


class ComputerExecutionFactValidationError(ValueError):
    """Raised when a direct-supervised execution fact is not exact or coherent."""


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionIntentFact:
    """The exact metadata-only canonical fact written before provider work."""

    schema_id: str
    operation_id: str
    profile_id: str
    command_name: str
    actor_id: str
    command_origin: str
    authority_scope: str
    challenge_id: str
    authority_id: str
    authority_digest: str
    binding: ComputerExecutionBinding
    policy: ComputerExecutionDirectPolicy
    limits: ComputerExecutionLimits
    plan_commitment: str
    physical_resource_lock_id: str
    request_schema_id: str
    warning_id: str
    http_idempotency_request_digest: str | None
    request_content_persisted: bool
    response_content_persisted: bool
    recorded_at: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionIntentFact values must be host-authored.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_intent_payload(self))

    def __repr__(self) -> str:
        return "<Computer execution intent fact>"


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionTerminalFact:
    """The exact content-free summary of one known provider response."""

    schema_id: str
    operation_id: str
    intent_event_id: str
    authority_id: str
    authority_digest: str
    binding_digest: str
    policy_digest: str
    limits_digest: str
    provider_outcome: str
    streams_present: bool
    termination_kind: str | None
    termination_code: int | None
    stdout_retained_byte_count: int | None
    stdout_complete: bool | None
    stderr_retained_byte_count: int | None
    stderr_complete: bool | None
    request_content_persisted: bool
    response_content_persisted: bool
    recorded_at: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionTerminalFact values must be host-authored.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_terminal_payload(self))

    def __repr__(self) -> str:
        return "<Computer execution terminal fact>"


def build_computer_execution_intent_fact(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
    http_idempotency_request_digest: str | None,
    recorded_at: str,
) -> ComputerExecutionIntentFact:
    """Build T1's full immutable binding/policy/limits fact.

    The consumed challenge and authority supply the already admitted operation
    identity. No request, displayed plan, token, runtime callable, or provider
    object can be represented by this API.
    """

    exact_challenge = _revalidate_challenge(challenge)
    exact_authority = _revalidate_authority(authority)
    exact_binding = _revalidate_binding(binding)
    exact_policy = _revalidate_policy(policy)
    exact_limits = _revalidate_limits(
        limits,
        platform_family=exact_binding.platform_family,
    )
    _validate_authority_binding_links(
        authority=exact_authority,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
    )
    _validate_challenge_authority_binding_links(
        challenge=exact_challenge,
        authority=exact_authority,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
    )
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp(exact_authority.consumed_at):
        raise ComputerExecutionFactValidationError(
            "intent recorded_at must not precede authority consumption."
        )

    fact = _new_intent_fact(
        schema_id=COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID,
        operation_id=exact_authority.operation_id,
        profile_id=exact_binding.profile_id,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        actor_id=exact_authority.actor_id,
        command_origin=exact_authority.command_origin,
        authority_scope=exact_authority.authority_scope,
        challenge_id=exact_authority.challenge_id,
        authority_id=exact_authority.authority_id,
        authority_digest=exact_authority.authority_digest,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
        plan_commitment=exact_authority.plan_commitment,
        physical_resource_lock_id=exact_binding.physical_resource_lock_id,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        http_idempotency_request_digest=http_idempotency_request_digest,
        request_content_persisted=False,
        response_content_persisted=False,
        recorded_at=recorded_at,
    )
    _validate_intent_fact(fact)
    validate_computer_execution_intent_authority(
        fact,
        challenge=exact_challenge,
        authority=exact_authority,
    )
    return fact


def parse_computer_execution_intent_fact(
    value: object,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> ComputerExecutionIntentFact:
    """Parse a canonical intent with its exact consumed admission records."""

    fact = _parse_computer_execution_intent_fact_structure(value)
    validate_computer_execution_intent_authority(
        fact,
        challenge=challenge,
        authority=authority,
    )
    return fact


def _parse_computer_execution_intent_fact_structure(
    value: object,
) -> ComputerExecutionIntentFact:
    payload = _closed_object(value, _INTENT_FIELDS, "computer execution intent fact")
    try:
        binding = parse_computer_execution_binding(payload["binding"])
        policy = parse_computer_execution_direct_policy(payload["policy"])
        limits = parse_computer_execution_limits(
            payload["limits"],
            platform_family=binding.platform_family,
        )
    except ComputerResourceBindingValidationError as exc:
        raise ComputerExecutionFactValidationError(
            "computer execution intent nested provenance is invalid."
        ) from exc
    fact = _new_intent_fact(
        schema_id=payload["schema_id"],
        operation_id=payload["operation_id"],
        profile_id=payload["profile_id"],
        command_name=payload["command_name"],
        actor_id=payload["actor_id"],
        command_origin=payload["command_origin"],
        authority_scope=payload["authority_scope"],
        challenge_id=payload["challenge_id"],
        authority_id=payload["authority_id"],
        authority_digest=payload["authority_digest"],
        binding=binding,
        policy=policy,
        limits=limits,
        plan_commitment=payload["plan_commitment"],
        physical_resource_lock_id=payload["physical_resource_lock_id"],
        request_schema_id=payload["request_schema_id"],
        warning_id=payload["warning_id"],
        http_idempotency_request_digest=payload["http_idempotency_request_digest"],
        request_content_persisted=payload["request_content_persisted"],
        response_content_persisted=payload["response_content_persisted"],
        recorded_at=payload["recorded_at"],
    )
    _validate_intent_fact(fact)
    return fact


def revalidate_computer_execution_intent_fact(
    value: object,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> ComputerExecutionIntentFact:
    if type(value) is not ComputerExecutionIntentFact:
        raise ComputerExecutionFactValidationError(
            "intent fact must be an exact ComputerExecutionIntentFact."
        )
    parsed = parse_computer_execution_intent_fact(
        value.payload,
        challenge=challenge,
        authority=authority,
    )
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution intent fact is invalid.")
    return value


def _revalidate_intent_fact_structure(value: object) -> ComputerExecutionIntentFact:
    if type(value) is not ComputerExecutionIntentFact:
        raise ComputerExecutionFactValidationError(
            "intent fact must be an exact ComputerExecutionIntentFact."
        )
    parsed = _parse_computer_execution_intent_fact_structure(value.payload)
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution intent fact is invalid.")
    return value


def validate_computer_execution_intent_authority(
    fact: ComputerExecutionIntentFact,
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
) -> None:
    """Cross-check an intent against its consumed challenge and authority."""

    exact_fact = _revalidate_intent_fact_structure(fact)
    exact_challenge = _revalidate_challenge(challenge)
    exact_authority = _revalidate_authority(authority)
    comparisons = (
        (exact_fact.operation_id, exact_authority.operation_id),
        (exact_fact.actor_id, exact_authority.actor_id),
        (exact_fact.command_origin, exact_authority.command_origin),
        (exact_fact.authority_scope, exact_authority.authority_scope),
        (exact_fact.challenge_id, exact_authority.challenge_id),
        (exact_fact.authority_id, exact_authority.authority_id),
        (exact_fact.authority_digest, exact_authority.authority_digest),
        (exact_fact.binding.digest, exact_authority.binding_digest),
        (exact_fact.policy.digest, exact_authority.policy_digest),
        (exact_fact.limits.digest, exact_authority.limits_digest),
        (exact_fact.plan_commitment, exact_authority.plan_commitment),
        (exact_fact.binding.host_generation_id, exact_authority.host_generation_id),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent does not match its supervised authority."
        )
    _validate_authority_binding_links(
        authority=exact_authority,
        binding=exact_fact.binding,
        policy=exact_fact.policy,
        limits=exact_fact.limits,
    )
    _validate_challenge_authority_binding_links(
        challenge=exact_challenge,
        authority=exact_authority,
        binding=exact_fact.binding,
        policy=exact_fact.policy,
        limits=exact_fact.limits,
    )
    challenge_comparisons = (
        (exact_fact.operation_id, exact_challenge.operation_id),
        (exact_fact.actor_id, exact_challenge.actor_id),
        (exact_fact.command_name, exact_challenge.command_name),
        (exact_fact.command_origin, exact_challenge.command_origin),
        (exact_fact.authority_scope, exact_challenge.authority_scope),
        (exact_fact.challenge_id, exact_challenge.challenge_id),
        (exact_fact.authority_id, exact_challenge.authority_id),
        (exact_fact.binding.digest, exact_challenge.binding_digest),
        (exact_fact.policy.digest, exact_challenge.policy_digest),
        (exact_fact.limits.digest, exact_challenge.limits_digest),
        (exact_fact.plan_commitment, exact_challenge.plan_commitment),
        (
            exact_fact.physical_resource_lock_id,
            exact_challenge.physical_resource_lock_id,
        ),
        (exact_fact.request_schema_id, exact_challenge.request_schema_id),
        (exact_fact.warning_id, exact_challenge.warning_id),
    )
    if any(left != right for left, right in challenge_comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent does not match its consumed challenge."
        )
    if _timestamp(exact_fact.recorded_at) < _timestamp(exact_authority.consumed_at):
        raise ComputerExecutionFactValidationError(
            "computer execution intent precedes its authority consumption."
        )


def validate_computer_execution_intent_operation(
    fact: ComputerExecutionIntentFact,
    *,
    operation: ComputerExecutionOperationRecord,
    intent_event_id: str,
) -> None:
    """Cross-check the metadata projection against its canonical intent fact."""

    exact_fact = _revalidate_intent_fact_structure(fact)
    exact_operation = _revalidate_operation(operation)
    _require_uuid("intent_event_id", intent_event_id)
    comparisons = (
        (exact_fact.operation_id, exact_operation.operation_id),
        (exact_fact.profile_id, exact_operation.profile_id),
        (exact_fact.command_name, exact_operation.command_name),
        (exact_fact.actor_id, exact_operation.actor_id),
        (exact_fact.command_origin, exact_operation.command_origin),
        (exact_fact.authority_scope, exact_operation.authority_scope),
        (exact_fact.challenge_id, exact_operation.challenge_id),
        (exact_fact.authority_id, exact_operation.authority_id),
        (exact_fact.authority_digest, exact_operation.authority_digest),
        (exact_fact.binding.digest, exact_operation.binding_digest),
        (exact_fact.policy.digest, exact_operation.policy_digest),
        (exact_fact.limits.digest, exact_operation.limits_digest),
        (exact_fact.plan_commitment, exact_operation.plan_commitment),
        (exact_fact.physical_resource_lock_id, exact_operation.physical_resource_lock_id),
        (exact_fact.request_schema_id, exact_operation.request_schema_id),
        (exact_fact.warning_id, exact_operation.warning_id),
        (
            exact_fact.http_idempotency_request_digest,
            exact_operation.http_idempotency_request_digest,
        ),
        (exact_fact.recorded_at, exact_operation.created_at),
        (intent_event_id, exact_operation.intent_event_id),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution operation does not match its canonical intent fact."
        )


def build_computer_execution_terminal_fact(
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
    response: ComputerExecutionResponse,
    recorded_at: str,
) -> ComputerExecutionTerminalFact:
    """Reduce one validated provider response to bounded durable metadata."""

    exact_intent = _revalidate_intent_fact_structure(intent)
    _require_uuid("intent_event_id", intent_event_id)
    exact_response = _revalidate_response(response)
    if exact_response.contract_id != exact_intent.binding.contract_id:
        raise ComputerExecutionFactValidationError(
            "provider response contract does not match the intent binding."
        )
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp(exact_intent.recorded_at):
        raise ComputerExecutionFactValidationError(
            "terminal recorded_at must not precede intent recorded_at."
        )

    response_payload = exact_response.payload
    termination = response_payload.get("termination")
    stdout = response_payload.get("stdout")
    stderr = response_payload.get("stderr")
    streams_present = stdout is not None
    if streams_present:
        assert stderr is not None
        if stdout["byte_count"] > exact_intent.limits.stdout_bytes:
            raise ComputerExecutionFactValidationError(
                "provider stdout exceeds the sealed retained-byte limit."
            )
        if stderr["byte_count"] > exact_intent.limits.stderr_bytes:
            raise ComputerExecutionFactValidationError(
                "provider stderr exceeds the sealed retained-byte limit."
            )

    fact = _new_terminal_fact(
        schema_id=COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID,
        operation_id=exact_intent.operation_id,
        intent_event_id=intent_event_id,
        authority_id=exact_intent.authority_id,
        authority_digest=exact_intent.authority_digest,
        binding_digest=exact_intent.binding.digest,
        policy_digest=exact_intent.policy.digest,
        limits_digest=exact_intent.limits.digest,
        provider_outcome=exact_response.outcome,
        streams_present=streams_present,
        termination_kind=None if termination is None else termination["kind"],
        termination_code=None if termination is None else termination["code"],
        stdout_retained_byte_count=None if stdout is None else stdout["byte_count"],
        stdout_complete=None if stdout is None else stdout["complete"],
        stderr_retained_byte_count=None if stderr is None else stderr["byte_count"],
        stderr_complete=None if stderr is None else stderr["complete"],
        request_content_persisted=False,
        response_content_persisted=False,
        recorded_at=recorded_at,
    )
    _validate_terminal_fact(fact)
    validate_computer_execution_terminal_intent(
        fact,
        intent=exact_intent,
        intent_event_id=intent_event_id,
    )
    return fact


def parse_computer_execution_terminal_fact(
    value: object,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> ComputerExecutionTerminalFact:
    """Parse a canonical terminal only with its exact intent/contract context."""

    payload = _closed_object(value, _TERMINAL_FIELDS, "computer execution terminal fact")
    fact = _new_terminal_fact(**{field: payload[field] for field in _TERMINAL_FIELDS})
    _validate_terminal_fact(fact)
    validate_computer_execution_terminal_intent(
        fact,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    return fact


def revalidate_computer_execution_terminal_fact(
    value: object,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> ComputerExecutionTerminalFact:
    if type(value) is not ComputerExecutionTerminalFact:
        raise ComputerExecutionFactValidationError(
            "terminal fact must be an exact ComputerExecutionTerminalFact."
        )
    parsed = parse_computer_execution_terminal_fact(
        value.payload,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution terminal fact is invalid.")
    return value


def _revalidate_terminal_fact_structure(
    value: object,
) -> ComputerExecutionTerminalFact:
    if type(value) is not ComputerExecutionTerminalFact:
        raise ComputerExecutionFactValidationError(
            "terminal fact must be an exact ComputerExecutionTerminalFact."
        )
    payload = _closed_object(
        value.payload,
        _TERMINAL_FIELDS,
        "computer execution terminal fact",
    )
    parsed = _new_terminal_fact(**{field: payload[field] for field in _TERMINAL_FIELDS})
    _validate_terminal_fact(parsed)
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution terminal fact is invalid.")
    return value


def validate_computer_execution_terminal_intent(
    fact: ComputerExecutionTerminalFact,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> None:
    """Prove one terminal is the exact metadata-only successor of one intent."""

    exact_fact = _revalidate_terminal_fact_structure(fact)
    exact_intent = _revalidate_intent_fact_structure(intent)
    _require_uuid("intent_event_id", intent_event_id)
    comparisons = (
        (exact_fact.operation_id, exact_intent.operation_id),
        (exact_fact.intent_event_id, intent_event_id),
        (exact_fact.authority_id, exact_intent.authority_id),
        (exact_fact.authority_digest, exact_intent.authority_digest),
        (exact_fact.binding_digest, exact_intent.binding.digest),
        (exact_fact.policy_digest, exact_intent.policy.digest),
        (exact_fact.limits_digest, exact_intent.limits.digest),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution terminal does not match its canonical intent."
        )
    if _timestamp(exact_fact.recorded_at) < _timestamp(exact_intent.recorded_at):
        raise ComputerExecutionFactValidationError(
            "computer execution terminal precedes its intent."
        )
    if exact_fact.stdout_retained_byte_count is not None and (
        exact_fact.stdout_retained_byte_count > exact_intent.limits.stdout_bytes
    ):
        raise ComputerExecutionFactValidationError(
            "terminal stdout count exceeds the sealed intent limit."
        )
    if exact_fact.stderr_retained_byte_count is not None and (
        exact_fact.stderr_retained_byte_count > exact_intent.limits.stderr_bytes
    ):
        raise ComputerExecutionFactValidationError(
            "terminal stderr count exceeds the sealed intent limit."
        )
    _validate_termination_for_contract(
        exact_fact,
        contract_id=exact_intent.binding.contract_id,
    )


def validate_computer_execution_terminal_operation(
    fact: ComputerExecutionTerminalFact,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
    operation: ComputerExecutionOperationRecord,
    terminal_event_id: str,
) -> None:
    """Cross-check a terminal-recorded projection against its canonical fact."""

    exact_fact = revalidate_computer_execution_terminal_fact(
        fact,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    exact_operation = _revalidate_operation(operation)
    _require_uuid("terminal_event_id", terminal_event_id)
    if exact_operation.state is not ComputerExecutionOperationState.TERMINAL_RECORDED:
        raise ComputerExecutionFactValidationError(
            "terminal fact requires a terminal-recorded operation."
        )
    comparisons = (
        (exact_fact.operation_id, exact_operation.operation_id),
        (exact_fact.intent_event_id, exact_operation.intent_event_id),
        (terminal_event_id, exact_operation.terminal_event_id),
        (exact_fact.authority_id, exact_operation.authority_id),
        (exact_fact.authority_digest, exact_operation.authority_digest),
        (exact_fact.binding_digest, exact_operation.binding_digest),
        (exact_fact.policy_digest, exact_operation.policy_digest),
        (exact_fact.limits_digest, exact_operation.limits_digest),
        (exact_fact.provider_outcome, exact_operation.provider_outcome),
        (exact_fact.recorded_at, exact_operation.updated_at),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution operation does not match its canonical terminal fact."
        )


def _validate_intent_fact(fact: ComputerExecutionIntentFact) -> None:
    _require_literal("schema_id", fact.schema_id, COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID)
    _require_uuid("operation_id", fact.operation_id)
    _require_literal("profile_id", fact.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal("command_name", fact.command_name, COMPUTER_EXECUTION_COMMAND_NAME)
    _require_literal("actor_id", fact.actor_id, COMPUTER_EXECUTION_ACTOR_ID)
    _require_origin(fact.command_origin)
    _require_authority_scope(fact.authority_scope)
    _require_uuid("challenge_id", fact.challenge_id)
    _require_uuid("authority_id", fact.authority_id)
    _require_sha256("authority_digest", fact.authority_digest)
    exact_binding = _revalidate_binding(fact.binding)
    exact_policy = _revalidate_policy(fact.policy)
    exact_limits = _revalidate_limits(
        fact.limits,
        platform_family=exact_binding.platform_family,
    )
    _require_plan_commitment(fact.plan_commitment)
    _require_sha256("physical_resource_lock_id", fact.physical_resource_lock_id)
    _require_literal(
        "request_schema_id",
        fact.request_schema_id,
        COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    )
    _require_literal("warning_id", fact.warning_id, COMPUTER_EXECUTION_WARNING_ID)
    _require_false("request_content_persisted", fact.request_content_persisted)
    _require_false("response_content_persisted", fact.response_content_persisted)
    _require_timestamp("recorded_at", fact.recorded_at)

    binding_digest = computer_execution_binding_digest(exact_binding)
    policy_digest = computer_execution_policy_digest(exact_policy)
    limits_digest = computer_execution_limits_digest(exact_limits)
    comparisons = (
        (fact.profile_id, exact_binding.profile_id),
        (fact.actor_id, exact_policy.actor_id),
        (fact.command_origin in exact_policy.allowed_origins, True),
        (fact.physical_resource_lock_id, exact_binding.physical_resource_lock_id),
        (binding_digest, exact_binding.binding_digest),
        (policy_digest, exact_binding.policy_digest),
        (policy_digest, exact_policy.digest),
        (limits_digest, exact_binding.limits_digest),
        (limits_digest, exact_policy.limits_digest),
        (limits_digest, exact_limits.digest),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution intent nested provenance is inconsistent."
        )

    if fact.command_origin == "local.cli":
        if fact.http_idempotency_request_digest is not None:
            raise ComputerExecutionFactValidationError(
                "CLI intent cannot carry an HTTP idempotency request digest."
            )
    else:
        digest = _require_sha256(
            "http_idempotency_request_digest",
            fact.http_idempotency_request_digest,
        )
        expected = computer_execution_http_idempotency_request_digest(
            binding_digest=binding_digest,
            challenge_id=fact.challenge_id,
            plan_commitment=fact.plan_commitment,
            request_schema_id=fact.request_schema_id,
            authority_scope=fact.authority_scope,
        )
        if not hmac.compare_digest(digest, expected):
            raise ComputerExecutionFactValidationError(
                "HTTP intent idempotency request digest is inconsistent."
            )


def _validate_authority_binding_links(
    *,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
) -> None:
    comparisons = (
        (authority.binding_digest, binding.digest),
        (authority.policy_digest, policy.digest),
        (authority.limits_digest, limits.digest),
        (binding.policy_digest, policy.digest),
        (binding.limits_digest, limits.digest),
        (policy.limits_digest, limits.digest),
        (binding.host_generation_id, authority.host_generation_id),
        (binding.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID),
        (policy.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID),
        (policy.actor_id, authority.actor_id),
        (policy.presenter_id, authority.presenter_id),
        (policy.approval_method, authority.approval_method),
        (authority.command_origin in policy.allowed_origins, True),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "supervised authority does not match the sealed binding, policy, and limits."
        )


def _validate_challenge_authority_binding_links(
    *,
    challenge: ComputerSupervisedChallenge,
    authority: ComputerSupervisedAuthority,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
) -> None:
    if challenge.state is not ComputerSupervisedChallengeState.CONSUMED:
        raise ComputerExecutionFactValidationError(
            "intent facts require an exact consumed challenge."
        )
    comparisons = (
        (challenge.challenge_id, authority.challenge_id),
        (challenge.operation_id, authority.operation_id),
        (challenge.authority_id, authority.authority_id),
        (challenge.actor_id, authority.actor_id),
        (challenge.command_origin, authority.command_origin),
        (challenge.authority_scope, authority.authority_scope),
        (challenge.presenter_id, authority.presenter_id),
        (challenge.approval_method, authority.approval_method),
        (challenge.host_generation_id, authority.host_generation_id),
        (challenge.host_generation_id, binding.host_generation_id),
        (challenge.resource_reference, binding.resource_reference),
        (challenge.physical_resource_lock_id, binding.physical_resource_lock_id),
        (challenge.binding_digest, binding.digest),
        (challenge.policy_digest, policy.digest),
        (challenge.limits_digest, limits.digest),
        (challenge.plan_commitment, authority.plan_commitment),
        (challenge.request_schema_id, COMPUTER_EXECUTE_REQUEST_SCHEMA_ID),
        (challenge.warning_id, COMPUTER_EXECUTION_WARNING_ID),
        (challenge.approved_at, authority.approved_at),
        (challenge.consumed_at, authority.consumed_at),
        (challenge.expires_at, authority.expires_at),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "consumed challenge, authority, binding, policy, and limits do not match."
        )


def _validate_terminal_fact(fact: ComputerExecutionTerminalFact) -> None:
    _require_literal("schema_id", fact.schema_id, COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID)
    _require_uuid("operation_id", fact.operation_id)
    _require_uuid("intent_event_id", fact.intent_event_id)
    _require_uuid("authority_id", fact.authority_id)
    for field_name in (
        "authority_digest",
        "binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        _require_sha256(field_name, getattr(fact, field_name))
    if type(fact.provider_outcome) is not str or (
        fact.provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
    ):
        raise ComputerExecutionFactValidationError("provider_outcome is unsupported.")
    _require_bool("streams_present", fact.streams_present)
    _require_false("request_content_persisted", fact.request_content_persisted)
    _require_false("response_content_persisted", fact.response_content_persisted)
    _require_timestamp("recorded_at", fact.recorded_at)

    stream_values = (
        fact.stdout_retained_byte_count,
        fact.stdout_complete,
        fact.stderr_retained_byte_count,
        fact.stderr_complete,
    )
    if not fact.streams_present:
        if fact.termination_kind is not None or fact.termination_code is not None:
            raise ComputerExecutionFactValidationError(
                "a streamless terminal fact cannot carry termination metadata."
            )
        if any(value is not None for value in stream_values):
            raise ComputerExecutionFactValidationError(
                "a streamless terminal fact cannot carry stream metadata."
            )
        if fact.provider_outcome not in {
            COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
            COMPUTER_EXECUTION_OUTCOME_CANCELLED,
            COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
        }:
            raise ComputerExecutionFactValidationError(
                "provider outcome requires observed termination and streams."
            )
        return

    if type(fact.termination_kind) is not str or fact.termination_kind not in {
        "exit_code",
        "signal",
    }:
        raise ComputerExecutionFactValidationError(
            "observed terminal facts require a supported termination kind."
        )
    code = _require_integer(
        "termination_code",
        fact.termination_code,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    )
    if fact.termination_kind == "signal" and code == 0:
        raise ComputerExecutionFactValidationError("signal termination code must be positive.")
    if fact.termination_kind == "signal" and code > COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE:
        raise ComputerExecutionFactValidationError(
            "signal termination code exceeds the shared response contract range."
        )
    _require_integer(
        "stdout_retained_byte_count",
        fact.stdout_retained_byte_count,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    _require_bool("stdout_complete", fact.stdout_complete)
    _require_integer(
        "stderr_retained_byte_count",
        fact.stderr_retained_byte_count,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    _require_bool("stderr_complete", fact.stderr_complete)

    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED:
        raise ComputerExecutionFactValidationError(
            "launch_failed terminal facts cannot carry observations."
        )
    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_COMPLETED and not (
        fact.stdout_complete and fact.stderr_complete
    ):
        raise ComputerExecutionFactValidationError(
            "completed terminal fact streams must both be complete."
        )
    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED and (
        fact.stdout_complete and fact.stderr_complete
    ):
        raise ComputerExecutionFactValidationError(
            "output_limit_exceeded requires at least one incomplete stream."
        )


def _validate_termination_for_contract(
    fact: ComputerExecutionTerminalFact,
    *,
    contract_id: str,
) -> None:
    if not fact.streams_present:
        return
    assert fact.termination_kind is not None
    assert fact.termination_code is not None
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID:
        maximum = (
            COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE
            if fact.termination_kind == "exit_code"
            else COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE
        )
        if fact.termination_code > maximum:
            raise ComputerExecutionFactValidationError(
                "terminal termination code exceeds the POSIX contract range."
            )
        return
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        if fact.termination_kind != "exit_code":
            raise ComputerExecutionFactValidationError(
                "Windows terminal facts cannot report signal termination."
            )
        return
    raise ComputerExecutionFactValidationError(
        "intent binding carries an unsupported computer execution contract."
    )


def _new_intent_fact(**values: Any) -> ComputerExecutionIntentFact:
    value = object.__new__(ComputerExecutionIntentFact)
    for field_name in _INTENT_FIELDS:
        object.__setattr__(value, field_name, values[field_name])
    return value


def _new_terminal_fact(**values: Any) -> ComputerExecutionTerminalFact:
    value = object.__new__(ComputerExecutionTerminalFact)
    for field_name in _TERMINAL_FIELDS:
        object.__setattr__(value, field_name, values[field_name])
    return value


def _intent_payload(fact: ComputerExecutionIntentFact) -> dict[str, Any]:
    return {
        "schema_id": fact.schema_id,
        "operation_id": fact.operation_id,
        "profile_id": fact.profile_id,
        "command_name": fact.command_name,
        "actor_id": fact.actor_id,
        "command_origin": fact.command_origin,
        "authority_scope": fact.authority_scope,
        "challenge_id": fact.challenge_id,
        "authority_id": fact.authority_id,
        "authority_digest": fact.authority_digest,
        "binding": dict(to_json_compatible(fact.binding.payload)),
        "policy": dict(to_json_compatible(fact.policy.payload)),
        "limits": dict(to_json_compatible(fact.limits.payload)),
        "plan_commitment": fact.plan_commitment,
        "physical_resource_lock_id": fact.physical_resource_lock_id,
        "request_schema_id": fact.request_schema_id,
        "warning_id": fact.warning_id,
        "http_idempotency_request_digest": fact.http_idempotency_request_digest,
        "request_content_persisted": fact.request_content_persisted,
        "response_content_persisted": fact.response_content_persisted,
        "recorded_at": fact.recorded_at,
    }


def _terminal_payload(fact: ComputerExecutionTerminalFact) -> dict[str, Any]:
    return {field_name: getattr(fact, field_name) for field_name in _TERMINAL_FIELDS}


def _closed_object(
    value: object,
    expected_fields: frozenset[str],
    field_name: str,
) -> Mapping[str, Any]:
    if type(value) not in {dict, MappingProxyType}:
        raise ComputerExecutionFactValidationError(f"{field_name} must be an exact JSON object.")
    if any(type(key) is not str for key in value):
        raise ComputerExecutionFactValidationError(f"{field_name} keys must be exact strings.")
    if set(value) != expected_fields:
        raise ComputerExecutionFactValidationError(f"{field_name} fields are invalid.")
    return value


def _require_literal(field_name: str, value: object, literal: str) -> str:
    if type(value) is not str or value != literal:
        raise ComputerExecutionFactValidationError(f"{field_name} is unsupported.")
    return value


def _require_origin(value: object) -> str:
    if type(value) is not str or value not in {"local.cli", "local.http"}:
        raise ComputerExecutionFactValidationError(
            "command_origin must be local.cli or local.http."
        )
    return value


def _require_authority_scope(value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionFactValidationError("authority_scope must be an exact string.")
    try:
        byte_count = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ComputerExecutionFactValidationError(
            "authority_scope must contain only Unicode scalar values."
        ) from exc
    if not value or byte_count > 8_192 or value != value.strip() or "\x00" in value:
        raise ComputerExecutionFactValidationError("authority_scope is invalid.")
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_plan_commitment(value: object) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionFactValidationError(
            "plan_commitment must be a canonical HMAC-SHA-256 value."
        )
    return value


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _require_timestamp(field_name: str, value: object) -> datetime:
    if (
        type(value) is not str
        or len(value) != 20
        or _UTC_TIMESTAMP_PATTERN.fullmatch(value) is None
    ):
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be UTC RFC 3339 with second precision."
        )
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be UTC RFC 3339 with second precision."
        ) from exc


def _timestamp(value: str) -> datetime:
    return _require_timestamp("timestamp", value)


def _require_bool(field_name: str, value: object) -> bool:
    if type(value) is not bool:
        raise ComputerExecutionFactValidationError(f"{field_name} must be a Boolean.")
    return value


def _require_false(field_name: str, value: object) -> None:
    if type(value) is not bool or value:
        raise ComputerExecutionFactValidationError(f"{field_name} must be false.")


def _require_integer(
    field_name: str,
    value: object,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ComputerExecutionFactValidationError(
            f"{field_name} must be an integer from {minimum} through {maximum}."
        )
    return value


def _revalidate_authority(value: object) -> ComputerSupervisedAuthority:
    try:
        return revalidate_computer_supervised_authority(value)
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "authority must be an exact valid ComputerSupervisedAuthority."
        ) from exc


def _revalidate_challenge(value: object) -> ComputerSupervisedChallenge:
    try:
        return revalidate_computer_supervised_challenge(value)
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "challenge must be an exact valid ComputerSupervisedChallenge."
        ) from exc


def _revalidate_binding(value: object) -> ComputerExecutionBinding:
    try:
        return revalidate_computer_execution_binding(value)
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "binding must be an exact valid ComputerExecutionBinding."
        ) from exc


def _revalidate_policy(value: object) -> ComputerExecutionDirectPolicy:
    try:
        return revalidate_computer_execution_direct_policy(value)
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "policy must be an exact valid ComputerExecutionDirectPolicy."
        ) from exc


def _revalidate_limits(
    value: object,
    *,
    platform_family: str,
) -> ComputerExecutionLimits:
    try:
        return revalidate_computer_execution_limits(
            value,
            platform_family=platform_family,
        )
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "limits must be exact valid ComputerExecutionLimits."
        ) from exc


def _revalidate_operation(value: object) -> ComputerExecutionOperationRecord:
    try:
        return revalidate_computer_execution_operation_record(value)
    except (TypeError, ValueError) as exc:
        raise ComputerExecutionFactValidationError(
            "operation must be an exact valid ComputerExecutionOperationRecord."
        ) from exc


def _revalidate_response(value: object) -> ComputerExecutionResponse:
    if type(value) is not ComputerExecutionResponse:
        raise ComputerExecutionFactValidationError(
            "response must be an exact ComputerExecutionResponse."
        )
    try:
        parsed = ComputerExecutionResponse.from_payload(
            value.payload,
            contract_id=value.contract_id,
        )
    except ComputerExecutionContractValidationError as exc:
        raise ComputerExecutionFactValidationError("provider response is invalid.") from exc
    if parsed != value:
        raise ComputerExecutionFactValidationError("provider response is invalid.")
    return value
