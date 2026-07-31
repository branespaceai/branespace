from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)


@dataclass(frozen=True)
class RelationParticipantShape:
    role: str
    target_type: RelationTargetType
    target_id: str | None
    position: int
    missing_error: str


def relation_shape_error(
    relation: Relation,
    shapes: tuple[RelationParticipantShape, ...],
    *,
    invalid_error: str = "relation participants invalid",
) -> str | None:
    if len(relation.participants) != len(shapes):
        return invalid_error
    for shape in shapes:
        participant = participant_for_shape(relation, shape)
        if participant is None:
            return shape.missing_error
        if participant.position != shape.position:
            return invalid_error
    return None


def participant_for_shape(
    relation: Relation,
    shape: RelationParticipantShape,
) -> RelationParticipant | None:
    for participant in relation.participants:
        if (
            participant.role == shape.role
            and participant.target_type == shape.target_type
            and (shape.target_id is None or participant.target_id == shape.target_id)
        ):
            return participant
    return None
