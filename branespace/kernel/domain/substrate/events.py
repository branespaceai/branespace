from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_object,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretValueValidationError,
    parse_secret_deleted_payload,
    parse_secret_stored_payload,
    parse_secret_updated_payload,
    validate_no_raw_secret_values,
)


class EventValidationError(ValueError):
    """Raised when an event cannot be appended to the ledger."""


SECRET_LIFECYCLE_PAYLOAD_PARSERS = {
    SECRET_STORED_EVENT_TYPE: parse_secret_stored_payload,
    SECRET_UPDATED_EVENT_TYPE: parse_secret_updated_payload,
    SECRET_DELETED_EVENT_TYPE: parse_secret_deleted_payload,
}


@dataclass(frozen=True)
class Event:
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]
    created_at: str

    def __post_init__(self) -> None:
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int):
            raise EventValidationError("sequence must be an integer.")
        if self.sequence < 1:
            raise EventValidationError("sequence must be positive.")
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(self, "event_type", require_non_empty("event_type", self.event_type))
        object.__setattr__(self, "actor_id", validate_optional_actor_id(self.actor_id))
        object.__setattr__(self, "source", require_non_empty("source", self.source))
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        validate_event_payload(self.event_type, self.source, self.payload)
        object.__setattr__(self, "payload", freeze_json_like(self.payload))


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise EventValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise EventValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_optional_actor_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventValidationError("actor_id must be a string or None.")
    if value != value.strip() or not value:
        raise EventValidationError("actor_id must not be empty or padded.")
    return value


def validate_payload(payload: Mapping[str, Any]) -> None:
    validate_json_payload(payload)
    validate_payload_contains_no_raw_secret_values(payload)


def validate_event_payload(event_type: str, source: str, payload: Mapping[str, Any]) -> None:
    validate_json_payload(payload)
    parser = SECRET_LIFECYCLE_PAYLOAD_PARSERS.get(event_type)
    if source == SECRET_EVENT_SOURCE and parser is not None:
        try:
            parser(payload)
        except SecretLifecycleValidationError as exc:
            raise EventValidationError("secret lifecycle payload is invalid.") from exc
        return
    validate_payload_contains_no_raw_secret_values(payload)


def validate_json_payload(payload: Mapping[str, Any]) -> None:
    try:
        validate_json_object(payload)
    except JsonValueValidationError as exc:
        raise EventValidationError("payload must be a JSON object.") from exc


def validate_payload_contains_no_raw_secret_values(payload: Mapping[str, Any]) -> None:
    try:
        validate_no_raw_secret_values(payload)
    except SecretValueValidationError as exc:
        raise EventValidationError("payload must not contain raw secret values.") from exc


def validate_decoded_payload(payload: Any) -> dict[str, Any]:
    try:
        validate_json_object(payload)
    except JsonValueValidationError as exc:
        raise EventValidationError("payload must decode to a JSON object.") from exc
    if not isinstance(payload, dict):
        raise EventValidationError("payload must decode to a JSON object.")
    return payload
