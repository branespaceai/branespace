from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class EventValidationError(ValueError):
    """Raised when an event cannot be appended to the ledger."""


@dataclass(frozen=True)
class Event:
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: dict[str, Any]
    created_at: str


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise EventValidationError(f"{field_name} must be a string.")
    normalized = value.strip()
    if not normalized:
        raise EventValidationError(f"{field_name} must not be empty.")
    return normalized


def validate_payload(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise EventValidationError("payload must be a JSON object.")


def validate_decoded_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise EventValidationError("payload must decode to a JSON object.")
    return payload
