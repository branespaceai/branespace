from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

IDEMPOTENCY_TTL = timedelta(hours=24)
SECRET_SUPPLIED_MARKER = "<secret-supplied>"
SECRET_VALUE_FIELD = "secret_value"
SECRET_VALUES_FIELD = "secret_values"


def utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def redacted_setup_payload(value: Any) -> Any:
    return _redact_setup_payload(to_json_compatible(value))


def setup_request_digest(*, scope: CommandIdempotencyScope, payload: Mapping[str, Any]) -> str:
    redacted = redacted_setup_payload(payload)
    if not isinstance(redacted, Mapping):
        raise ValueError("setup payload must be a JSON object.")
    return command_idempotency_request_digest(scope=scope, payload=redacted)


def _redact_setup_payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _redact_field(key, value[key]) for key in sorted(value)}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [_redact_setup_payload(item) for item in value]
    return value


def _redact_field(key: str, value: Any) -> Any:
    if key == SECRET_VALUE_FIELD:
        return SECRET_SUPPLIED_MARKER
    if key == SECRET_VALUES_FIELD:
        return _redact_secret_values(value)
    return _redact_setup_payload(value)


def _redact_secret_values(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: SECRET_SUPPLIED_MARKER for key in sorted(value)}
    return SECRET_SUPPLIED_MARKER
