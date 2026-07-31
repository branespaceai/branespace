from __future__ import annotations

import re
from datetime import (
    UTC,
    datetime,
)
from enum import StrEnum
from typing import Any
from uuid import (
    RFC_4122,
    UUID,
)

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

COMPUTER_EXECUTION_DIRECT_PROFILE_ID = "computer.execute.direct_supervised.v1"
COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID = (
    "computer.execute.prepare_request.direct_supervised.v1"
)
COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID = (
    "computer.execute.challenge_packet.direct_supervised.v1"
)
COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID = "computer.execute.prepare_result.direct_supervised.v1"
COMPUTER_EXECUTION_PLAN_SCHEMA_ID = "computer.execute.plan.direct_supervised.v1"
COMPUTER_SUPERVISED_CHALLENGE_SCHEMA_ID = "computer.execute.supervised_challenge.v1"
COMPUTER_SUPERVISED_AUTHORITY_SCHEMA_ID = "computer.execute.supervised_authority.v1"
COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID = "computer.execute.operation_record.v1"
COMPUTER_RESOURCE_QUARANTINE_SCHEMA_ID = "computer.execute.resource_quarantine.v1"
COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID = "computer.execute.operation_inspection.v1"
COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID = "computer.execute.direct_result.v1"

COMPUTER_EXECUTION_COMMAND_NAME = "kernel.computer_executions.execute_supervised"
COMPUTER_EXECUTION_ACTOR_ID = "local.node.operator"
COMPUTER_EXECUTION_PRESENTER_ID = "computer.execute.presenter.local_cli_controlling_tty.v1"
COMPUTER_EXECUTION_APPROVAL_METHOD = "computer.execute.approval.controlling_tty_exact_phrase.v1"
COMPUTER_EXECUTION_WARNING_ID = "computer.execute.warning.trusted_host.v1"

COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL = "computer.execute.plan_commitment.hmac_sha256.v1"
COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL = "computer.execute.supervised_authority_digest.v1"
COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL = (
    "computer.execute.http_idempotency_request_digest.v1"
)

COMPUTER_EXECUTION_CHALLENGE_TOKEN_BYTES = 32
COMPUTER_EXECUTION_CHALLENGE_TOKEN_CHARACTERS = 43
COMPUTER_EXECUTION_CHALLENGE_LIFETIME_SECONDS = 300
COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES = 8_192
COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES = 131_072
COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES = 131_072
COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES = 262_144
COMPUTER_EXECUTION_MAX_PLAN_BYTES = 65_536

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_REASON_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$", re.ASCII)
_UTC_TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    re.ASCII,
)


class ComputerExecutionSupervisionValidationError(ValueError):
    """Raised when direct-supervised computer execution data is invalid."""


class ComputerSupervisedChallengeState(StrEnum):
    PREPARED = "prepared"
    APPROVED = "approved"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class ComputerSupervisedChallengeInvalidationCode(StrEnum):
    EXPIRED = "expired"
    GENERATION_CHANGED = "generation_changed"
    BINDING_CHANGED = "binding_changed"
    POLICY_CHANGED = "policy_changed"
    LIMITS_CHANGED = "limits_changed"
    PRESENTER_DENIED = "presenter_denied"
    REPLACED = "replaced"


class ComputerExecutionOperationState(StrEnum):
    INTENT_RECORDED = "intent_recorded"
    TERMINAL_RECORDED = "terminal_recorded"


class ComputerExecutionDirectResultState(StrEnum):
    COMMAND_DENIED = "command_denied"
    UNAVAILABLE = "unavailable"
    CHALLENGE_REQUIRED = "challenge_required"
    CHALLENGE_EXPIRED = "challenge_expired"
    APPROVAL_DENIED = "approval_denied"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    RESOURCE_QUARANTINED = "resource_quarantined"
    OUTCOME_UNKNOWN = "outcome_unknown"
    SUCCEEDED = "succeeded"


class ComputerExecutionDuplicateState(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


def _request_payload(request: ComputerExecutionRequest) -> dict[str, Any]:
    _require_exact_type("request", request, ComputerExecutionRequest)
    payload = to_json_compatible(request.payload)
    if type(payload) is not dict:
        raise ComputerExecutionSupervisionValidationError(
            "computer execution request payload is invalid."
        )
    return payload


def _require_exact_object(
    value: object,
    expected_fields: set[str],
    field_name: str,
) -> dict[str, Any]:
    if type(value) is not dict:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact JSON object."
        )
    if len(value) != len(expected_fields):
        raise ComputerExecutionSupervisionValidationError(f"{field_name} fields are invalid.")
    if any(type(key) is not str for key in value):
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} keys must be exact strings."
        )
    if any(key not in expected_fields for key in value):
        raise ComputerExecutionSupervisionValidationError(f"{field_name} fields are invalid.")
    return value


def _require_exact_request_transport(value: object) -> dict[str, Any]:
    payload = _require_exact_object(
        value,
        {"schema_version", "executable", "arguments", "cwd"},
        "computer execution request",
    )
    if type(payload["schema_version"]) is not int:
        raise ComputerExecutionSupervisionValidationError(
            "request schema_version must be an exact integer."
        )
    if type(payload["executable"]) is not str or type(payload["cwd"]) is not str:
        raise ComputerExecutionSupervisionValidationError("request paths must be exact strings.")
    arguments = payload["arguments"]
    if type(arguments) is not list:
        raise ComputerExecutionSupervisionValidationError(
            "request arguments must be an exact array of strings."
        )
    if len(arguments) > COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT:
        raise ComputerExecutionSupervisionValidationError(
            "request argument count exceeds the supported limit."
        )
    if any(type(argument) is not str for argument in arguments):
        raise ComputerExecutionSupervisionValidationError(
            "request arguments must be an exact array of strings."
        )
    return payload


def _require_exact_type(field_name: str, value: object, expected: type[Any]) -> None:
    if type(value) is not expected:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact {expected.__name__}."
        )


def _require_exact_contract_id(value: object) -> str:
    if type(value) is not str or value not in (
        COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ):
        raise ComputerExecutionSupervisionValidationError(
            "contract_id must be an exact supported string."
        )
    return value


def _require_literal(field_name: str, value: object, expected: str) -> str:
    if type(value) is not str or value != expected:
        raise ComputerExecutionSupervisionValidationError(f"{field_name} must be {expected}.")
    return value


def _require_origin(value: object) -> str:
    if type(value) is not str or value not in ("local.cli", "local.http"):
        raise ComputerExecutionSupervisionValidationError(
            "command_origin must be local.cli or local.http."
        )
    return value


def _require_authority_scope(value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionSupervisionValidationError("authority_scope must be a string.")
    if (
        not value
        or len(value) > COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > COMPUTER_EXECUTION_MAX_AUTHORITY_SCOPE_UTF8_BYTES
    ):
        raise ComputerExecutionSupervisionValidationError("authority_scope is invalid.")
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 71 or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    return value


def _require_plan_commitment(value: object) -> str:
    if type(value) is not str or len(value) != 76 or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            "plan_commitment must be a canonical hmac-sha256 value."
        )
    return value


def _plan_commitment_bytes(value: object) -> bytes:
    commitment = _require_plan_commitment(value)
    return bytes.fromhex(commitment[len("hmac-sha256:") :])


def _require_fingerprint(value: object) -> str:
    if type(value) is not str or len(value) != 16 or _FINGERPRINT_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionSupervisionValidationError(
            "fingerprint must contain exactly 16 lowercase hexadecimal characters."
        )
    return value


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _require_optional_uuid(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return _require_uuid(field_name, value)


def _require_timestamp(field_name: str, value: object) -> datetime:
    if (
        type(value) is not str
        or len(value) != 20
        or _UTC_TIMESTAMP_PATTERN.fullmatch(value) is None
    ):
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a UTC RFC 3339 timestamp with second precision."
        )
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a UTC RFC 3339 timestamp with second precision."
        ) from exc


def _timestamp_value(value: str) -> datetime:
    return _require_timestamp("timestamp", value)


def _require_optional_timestamp(field_name: str, value: object) -> datetime | None:
    if value is None:
        return None
    return _require_timestamp(field_name, value)


def _require_enum(field_name: str, value: object, expected: type[StrEnum]) -> None:
    if type(value) is not expected:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be an exact {expected.__name__}."
        )


def _parse_enum(field_name: str, value: object, expected: type[StrEnum]) -> Any:
    if type(value) is not str or len(value) > 64:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} must be a supported exact string."
        )
    try:
        return expected(value)
    except ValueError as exc:
        raise ComputerExecutionSupervisionValidationError(f"{field_name} is unsupported.") from exc


def _require_exact_json_tree(value: object, field_name: str) -> None:
    if value is None or type(value) in {str, int, bool}:
        return
    if type(value) is list:
        for item in value:
            _require_exact_json_tree(item, field_name)
        return
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ComputerExecutionSupervisionValidationError(
                f"{field_name} keys must be exact strings."
            )
        for item in value.values():
            _require_exact_json_tree(item, field_name)
        return
    raise ComputerExecutionSupervisionValidationError(
        f"{field_name} must contain only exact JSON transport values."
    )


def _require_canonical_byte_limit(
    payload: dict[str, Any],
    maximum_bytes: int,
    field_name: str,
) -> None:
    if len(canonical_json_bytes(payload)) > maximum_bytes:
        raise ComputerExecutionSupervisionValidationError(
            f"{field_name} exceeds its canonical byte limit."
        )
