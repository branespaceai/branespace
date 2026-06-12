from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_object,
)
from branespace.kernel.domain.secrets import (
    SecretValueValidationError,
    validate_no_raw_secret_values,
)


class EventValidationError(ValueError):
    """Raised when an event cannot be appended to the ledger."""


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
        validate_payload(self.payload)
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
    try:
        validate_json_object(payload)
    except JsonValueValidationError as exc:
        raise EventValidationError("payload must be a JSON object.") from exc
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
