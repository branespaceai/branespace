from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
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
    payload: Mapping[str, Any]
    created_at: str

    def __post_init__(self) -> None:
        if not isinstance(self.sequence, int):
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
    normalized = value.strip()
    if not normalized:
        raise EventValidationError(f"{field_name} must not be empty.")
    return normalized


def validate_optional_actor_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventValidationError("actor_id must be a string or None.")
    if value != value.strip() or not value:
        raise EventValidationError("actor_id must not be empty or padded.")
    return value


def validate_payload(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise EventValidationError("payload must be a JSON object.")


def validate_decoded_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise EventValidationError("payload must decode to a JSON object.")
    return payload


def freeze_json_like(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: freeze_json_like(nested_value) for key, nested_value in value.items()}
        )
    if isinstance(value, list | tuple):
        return FrozenJsonArray(freeze_json_like(item) for item in value)
    return value


class FrozenJsonArray(Sequence[Any]):
    def __init__(self, values: Iterator[Any]) -> None:
        self._values = tuple(values)

    def __getitem__(self, index: int | slice) -> Any:
        return self._values[index]

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Sequence) and not isinstance(other, str | bytes | bytearray):
            return tuple(self) == tuple(other)
        return NotImplemented

    def __repr__(self) -> str:
        return repr(list(self._values))
