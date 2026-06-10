from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

BRANE_EVENT_SOURCE = "kernel.branes"
RELATION_EVENT_SOURCE = "kernel.relations"
BRANE_CREATED_EVENT_TYPE = "kernel.brane.created"
RELATION_CREATED_EVENT_TYPE = "kernel.relation.created"


class BraneValidationError(ValueError):
    """Raised when brane or relation data violates kernel invariants."""


@dataclass(frozen=True)
class Brane:
    id: str
    brane_type: str
    source_event_id: str
    created_at: str

    def __post_init__(self) -> None:
        require_non_empty("id", self.id)
        require_non_empty("brane_type", self.brane_type)
        require_non_empty("source_event_id", self.source_event_id)
        require_non_empty("created_at", self.created_at)


@dataclass(frozen=True)
class RelationParticipant:
    role: str
    brane_id: str
    position: int

    def __post_init__(self) -> None:
        require_non_empty("role", self.role)
        require_non_empty("brane_id", self.brane_id)
        if self.position < 1:
            raise BraneValidationError("relation participant position must be positive.")


@dataclass(frozen=True)
class Relation:
    id: str
    relation_type: str
    participants: tuple[RelationParticipant, ...]
    source_event_id: str
    created_at: str

    def __post_init__(self) -> None:
        require_non_empty("id", self.id)
        require_non_empty("relation_type", self.relation_type)
        validate_relation_participants(self.participants)
        require_non_empty("source_event_id", self.source_event_id)
        require_non_empty("created_at", self.created_at)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise BraneValidationError(f"{field_name} must be a string.")
    normalized = value.strip()
    if not normalized:
        raise BraneValidationError(f"{field_name} must not be empty.")
    return normalized


def validate_relation_participants(participants: Sequence[RelationParticipant]) -> None:
    if not isinstance(participants, Sequence):
        raise BraneValidationError("relation participants must be a sequence.")
    if len(participants) < 2:
        raise BraneValidationError("relation must have at least two participants.")

    positions = [participant.position for participant in participants]
    if positions != list(range(1, len(participants) + 1)):
        raise BraneValidationError("relation participant positions must be contiguous and ordered.")

    brane_ids = [participant.brane_id for participant in participants]
    if len(set(brane_ids)) != len(brane_ids):
        raise BraneValidationError("relation participants must reference distinct branes.")


def relation_participants_payload(
    participants: Sequence[RelationParticipant],
) -> list[dict[str, int | str]]:
    validate_relation_participants(participants)
    return [
        {
            "role": participant.role,
            "brane_id": participant.brane_id,
            "position": participant.position,
        }
        for participant in participants
    ]
