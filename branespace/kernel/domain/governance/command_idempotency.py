from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.secrets import is_raw_secret_shaped_scalar

MAX_IDEMPOTENCY_KEY_LENGTH = 128
MAX_PROFILE_NAMESPACE_UTF8_BYTES = 255
MAX_FAILURE_CATEGORY_LENGTH = 64
MAX_FAILURE_REASON_LENGTH = 256
SHA256_DIGEST_PREFIX = "sha256:"
SHA256_HEX_LENGTH = 64
LOWERCASE_HEX_DIGITS = frozenset("0123456789abcdef")
FAILURE_METADATA_CODE_LETTER_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz")
FAILURE_METADATA_CODE_FIRST_CHARS = FAILURE_METADATA_CODE_LETTER_CHARS | frozenset("0123456789")
FAILURE_METADATA_CODE_ALLOWED_CHARS = FAILURE_METADATA_CODE_FIRST_CHARS | frozenset("._-")
PROFILE_NAMESPACE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")


class CommandIdempotencyValidationError(ValueError):
    """Raised when command idempotency data violates invariants."""


class CommandIdempotencyRecordState(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class CommandIdempotencyReservationState(StrEnum):
    RESERVED = "reserved"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    DUPLICATE_FAILED = "duplicate_failed"
    CONFLICT = "conflict"


_RESERVATION_RECORD_STATE = {
    CommandIdempotencyReservationState.RESERVED: CommandIdempotencyRecordState.IN_PROGRESS,
    CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS: (
        CommandIdempotencyRecordState.IN_PROGRESS
    ),
    CommandIdempotencyReservationState.DUPLICATE_COMPLETED: (
        CommandIdempotencyRecordState.COMPLETED
    ),
    CommandIdempotencyReservationState.DUPLICATE_FAILED: CommandIdempotencyRecordState.FAILED,
}


@dataclass(frozen=True)
class CommandIdempotencyScope:
    command_name: str
    command_origin: str
    authority_scope: str
    caller_plugin_id: str | None = None
    capability_name: str | None = None
    requested_provider_id: str | None = None
    profile_namespace: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "command_name", require_non_empty("command_name", self.command_name)
        )
        object.__setattr__(
            self,
            "command_origin",
            require_non_empty("command_origin", self.command_origin),
        )
        object.__setattr__(
            self,
            "authority_scope",
            require_non_empty("authority_scope", self.authority_scope),
        )
        for field_name in ("caller_plugin_id", "capability_name", "requested_provider_id"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, require_non_empty(field_name, value))
        if self.profile_namespace is not None:
            object.__setattr__(
                self,
                "profile_namespace",
                validate_profile_namespace(self.profile_namespace),
            )


@dataclass(frozen=True)
class CommandIdempotencyRecord:
    scope: CommandIdempotencyScope
    idempotency_key: str
    request_digest: str
    state: CommandIdempotencyRecordState
    selected_provider_id: str | None
    invocation_id: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None
    failure_category: str | None
    failure_reason: str | None
    created_at: str
    updated_at: str
    expires_at: str

    def __post_init__(self) -> None:
        if not isinstance(self.scope, CommandIdempotencyScope):
            raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
        object.__setattr__(
            self,
            "idempotency_key",
            validate_idempotency_key(self.idempotency_key),
        )
        object.__setattr__(
            self,
            "request_digest",
            validate_digest(self.request_digest),
        )
        object.__setattr__(self, "state", validate_record_state(self.state))
        for field_name in ("selected_provider_id", "invocation_id", "trace_event_id"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, require_non_empty(field_name, value))
        if self.failure_category is not None:
            object.__setattr__(
                self,
                "failure_category",
                validate_failure_category(self.failure_category),
            )
        if self.failure_reason is not None:
            object.__setattr__(
                self,
                "failure_reason",
                validate_failure_reason(self.failure_reason),
            )
        if self.trace_event_sequence is not None and (
            isinstance(self.trace_event_sequence, bool)
            or not isinstance(self.trace_event_sequence, int)
            or self.trace_event_sequence < 1
        ):
            raise CommandIdempotencyValidationError("trace_event_sequence must be a positive int.")
        for field_name in ("created_at", "updated_at", "expires_at"):
            object.__setattr__(
                self, field_name, require_non_empty(field_name, getattr(self, field_name))
            )


@dataclass(frozen=True)
class CommandIdempotencyReservationResult:
    state: CommandIdempotencyReservationState
    record: CommandIdempotencyRecord
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", validate_reservation_state(self.state))
        if type(self.record) is not CommandIdempotencyRecord:
            raise CommandIdempotencyValidationError("record must be a CommandIdempotencyRecord.")
        expected_record_state = _RESERVATION_RECORD_STATE.get(self.state)
        if expected_record_state is not None and self.record.state is not expected_record_state:
            raise CommandIdempotencyValidationError(
                "reservation state and record state must be coherent."
            )
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))


def command_idempotency_request_digest(
    *,
    scope: CommandIdempotencyScope,
    payload: Mapping[str, Any],
) -> str:
    if not isinstance(scope, CommandIdempotencyScope):
        raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
    try:
        compatible_payload = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise CommandIdempotencyValidationError(f"payload must be JSON-compatible: {exc}") from exc
    if not isinstance(compatible_payload, dict):
        raise CommandIdempotencyValidationError("payload must be a JSON object.")
    canonical_scope = {
        "command_name": scope.command_name,
        "command_origin": scope.command_origin,
        "authority_scope": scope.authority_scope,
        "caller_plugin_id": scope.caller_plugin_id,
        "capability_name": scope.capability_name,
        "requested_provider_id": scope.requested_provider_id,
    }
    if scope.profile_namespace is not None:
        canonical_scope["profile_namespace"] = scope.profile_namespace
    canonical = json.dumps(
        {"scope": canonical_scope, "payload": compatible_payload},
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def validate_idempotency_key(value: str) -> str:
    normalized = require_non_empty("idempotency_key", value)
    if len(normalized) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise CommandIdempotencyValidationError("idempotency_key is too long.")
    if is_raw_secret_shaped_scalar(normalized):
        raise CommandIdempotencyValidationError(
            "idempotency_key must not look like raw secret material."
        )
    return normalized


def validate_profile_namespace(value: str) -> str:
    normalized = require_non_empty("profile_namespace", value)
    try:
        encoded = normalized.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CommandIdempotencyValidationError(
            "profile_namespace must be a bounded lowercase dotted identifier."
        ) from exc
    if (
        len(encoded) > MAX_PROFILE_NAMESPACE_UTF8_BYTES
        or PROFILE_NAMESPACE_PATTERN.fullmatch(normalized) is None
    ):
        raise CommandIdempotencyValidationError(
            "profile_namespace must be a bounded lowercase dotted identifier."
        )
    return normalized


def validate_digest(value: str) -> str:
    normalized = require_non_empty("request_digest", value)
    if not normalized.startswith(SHA256_DIGEST_PREFIX):
        raise CommandIdempotencyValidationError("request_digest must start with sha256:.")
    digest_suffix = normalized[len(SHA256_DIGEST_PREFIX) :]
    if len(digest_suffix) != SHA256_HEX_LENGTH or any(
        char not in LOWERCASE_HEX_DIGITS for char in digest_suffix
    ):
        raise CommandIdempotencyValidationError(
            "request_digest must be sha256: plus 64 lowercase hex characters."
        )
    return normalized


def validate_failure_category(value: str) -> str:
    return validate_failure_metadata_code(
        "failure_category",
        value,
        max_length=MAX_FAILURE_CATEGORY_LENGTH,
    )


def validate_failure_reason(value: str) -> str:
    return validate_failure_metadata_code(
        "failure_reason",
        value,
        max_length=MAX_FAILURE_REASON_LENGTH,
    )


def validate_failure_metadata_code(field_name: str, value: str, *, max_length: int) -> str:
    normalized = require_non_empty(field_name, value)
    if len(normalized) > max_length:
        raise CommandIdempotencyValidationError(f"{field_name} is too long.")
    if (
        normalized[0] not in FAILURE_METADATA_CODE_FIRST_CHARS
        or any(char not in FAILURE_METADATA_CODE_ALLOWED_CHARS for char in normalized)
        or not any(char in FAILURE_METADATA_CODE_LETTER_CHARS for char in normalized)
    ):
        raise CommandIdempotencyValidationError(
            f"{field_name} must use lowercase ASCII letters, digits, '.', '_', or '-', "
            "must start with a lowercase ASCII letter or digit, "
            "and must include at least one lowercase ASCII letter."
        )
    return normalized


def validate_record_state(value: CommandIdempotencyRecordState) -> CommandIdempotencyRecordState:
    if isinstance(value, CommandIdempotencyRecordState):
        return value
    try:
        return CommandIdempotencyRecordState(value)
    except (TypeError, ValueError) as exc:
        raise CommandIdempotencyValidationError(
            "state must be a valid CommandIdempotencyRecordState."
        ) from exc


def validate_reservation_state(
    value: CommandIdempotencyReservationState,
) -> CommandIdempotencyReservationState:
    if isinstance(value, CommandIdempotencyReservationState):
        return value
    try:
        return CommandIdempotencyReservationState(value)
    except (TypeError, ValueError) as exc:
        raise CommandIdempotencyValidationError(
            "state must be a valid CommandIdempotencyReservationState."
        ) from exc


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise CommandIdempotencyValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CommandIdempotencyValidationError(f"{field_name} must not be empty or padded.")
    return value
