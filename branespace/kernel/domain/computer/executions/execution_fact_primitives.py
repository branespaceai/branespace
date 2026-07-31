from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import (
    UTC,
    datetime,
)
from types import MappingProxyType
from typing import Any
from uuid import (
    RFC_4122,
    UUID,
)

from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    revalidate_computer_execution_operation_record,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionContractValidationError,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    revalidate_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    revalidate_computer_execution_direct_policy,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)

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
