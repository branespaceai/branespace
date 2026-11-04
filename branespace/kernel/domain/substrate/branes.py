from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

BRANE_EVENT_SOURCE = "kernel.branes"
RELATION_EVENT_SOURCE = "kernel.relations"
BRANE_CREATED_EVENT_TYPE = "kernel.brane.created"
RELATION_CREATED_EVENT_TYPE = "kernel.relation.created"


class BraneValidationError(ValueError):
    """Raised when brane or relation data violates kernel invariants."""


class RelationTargetType(StrEnum):
    BRANE = "brane"
    EVENT = "event"
    JOB = "job"
    RUN = "run"
    MOVE = "move"
    OBJECT = "object"
    PLUGIN = "plugin"
    CAPABILITY = "capability"
    POLICY = "policy"
    DEVICE = "device"


@dataclass(frozen=True)
class Brane:
    id: str
    brane_type: str
    source_event_id: str
    created_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(self, "brane_type", require_non_empty("brane_type", self.brane_type))
        object.__setattr__(
            self,
            "source_event_id",
            require_non_empty("source_event_id", self.source_event_id),
        )
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))


@dataclass(frozen=True)
class RelationParticipant:
    role: str
    target_type: RelationTargetType
    target_id: str
    position: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", require_non_empty("role", self.role))
        object.__setattr__(self, "target_id", require_non_empty("target_id", self.target_id))
        object.__setattr__(
            self,
            "target_type",
            validate_relation_target_type(self.target_type),
        )
        if isinstance(self.position, bool) or not isinstance(self.position, int):
            raise BraneValidationError("relation participant position must be an integer.")
        if self.position < 1:
            raise BraneValidationError("relation participant position must be positive.")


@dataclass(frozen=True)
class Relation:
    id: str
    relation_type: str
    participants: tuple[RelationParticipant, ...]
    source_event_id: str
    created_at: str
    weight: float = 1.0
    schema_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(
            self,
            "relation_type",
            require_non_empty("relation_type", self.relation_type),
        )
        try:
            normalized_participants = tuple(self.participants)
        except TypeError as exc:
            raise BraneValidationError("relation participants must be a sequence.") from exc
        validate_relation_participants(normalized_participants)
        object.__setattr__(self, "participants", normalized_participants)
        object.__setattr__(
            self,
            "source_event_id",
            require_non_empty("source_event_id", self.source_event_id),
        )
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        object.__setattr__(self, "weight", validate_relation_weight(self.weight))
        object.__setattr__(
            self,
            "schema_version",
            validate_relation_schema_version(self.schema_version),
        )


@dataclass(frozen=True)
class RelationDraft:
    """A relation to create; identity and canonical event belong to its writer."""

    relation_type: str
    participants: tuple[RelationParticipant, ...]
    weight: float = 1.0
    schema_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "relation_type", require_non_empty("relation_type", self.relation_type)
        )
        participants = tuple(self.participants)
        validate_relation_participants(participants)
        object.__setattr__(self, "participants", participants)
        object.__setattr__(self, "weight", validate_relation_weight(self.weight))
        object.__setattr__(
            self, "schema_version", validate_relation_schema_version(self.schema_version)
        )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise BraneValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise BraneValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_relation_participants(participants: Sequence[RelationParticipant]) -> None:
    if isinstance(participants, str | bytes | bytearray) or not isinstance(participants, Sequence):
        raise BraneValidationError("relation participants must be a sequence.")
    if len(participants) < 2:
        raise BraneValidationError("relation must have at least two participants.")
    for participant in participants:
        if not isinstance(participant, RelationParticipant):
            raise BraneValidationError("relation participants must be RelationParticipant values.")

    positions = [participant.position for participant in participants]
    if positions != list(range(1, len(participants) + 1)):
        raise BraneValidationError("relation participant positions must be contiguous and ordered.")

    targets = [(participant.target_type, participant.target_id) for participant in participants]
    if len(set(targets)) != len(targets):
        raise BraneValidationError("relation participants must reference distinct targets.")


def validate_relation_target_type(value: RelationTargetType | str) -> RelationTargetType:
    if isinstance(value, RelationTargetType):
        return value
    if isinstance(value, str):
        try:
            return RelationTargetType(value)
        except ValueError as exc:
            raise BraneValidationError("relation target type is not supported.") from exc
    raise BraneValidationError("relation target type must be a string.")


def validate_relation_weight(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise BraneValidationError("relation weight must be a number.")
    normalized = float(value)
    if not math.isfinite(normalized) or normalized < 0.0:
        raise BraneValidationError("relation weight must be a finite non-negative number.")
    return normalized


def validate_relation_schema_version(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BraneValidationError("relation schema version must be an integer.")
    if value < 1:
        raise BraneValidationError("relation schema version must be positive.")
    return value


def relation_participants_payload(
    participants: Sequence[RelationParticipant],
) -> list[dict[str, int | str]]:
    validate_relation_participants(participants)
    return [
        {
            "role": participant.role,
            "target_type": participant.target_type.value,
            "target_id": participant.target_id,
            "position": participant.position,
        }
        for participant in participants
    ]


def relation_brane_target_ids(participants: Sequence[RelationParticipant]) -> tuple[str, ...]:
    """Endpoints whose existence canonical relation creation must establish."""
    return tuple(p.target_id for p in participants if p.target_type is RelationTargetType.BRANE)
