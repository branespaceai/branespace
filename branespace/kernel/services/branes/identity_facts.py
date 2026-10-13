"""Canonical graph checks shared by concrete identity projection adapters."""

from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    LOCAL_IDENTITY_EVENT_TYPE,
    LOCAL_OPERATOR_BINDING,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    LocalIdentity,
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like


def require_brane_fact(brane: Brane | None, event: Event | None, *, brane_type: str) -> None:
    if (
        brane is None
        or event is None
        or brane.brane_type != brane_type
        or event.id != brane.source_event_id
        or event.event_type != BRANE_CREATED_EVENT_TYPE
        or event.source != BRANE_EVENT_SOURCE
        or event.payload != {"brane_id": brane.id, "brane_type": brane.brane_type}
    ):
        raise ResourceAuthorityError("Private authority brane provenance is invalid.")


def require_relation_fact(
    relation: Relation | None,
    event: Event | None,
    *,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> None:
    if (
        relation is None
        or event is None
        or relation.relation_type != relation_type
        or relation.participants != participants
        or relation.schema_version != 1
        or relation.weight != 1.0
        or event.id != relation.source_event_id
        or event.event_type != RELATION_CREATED_EVENT_TYPE
        or event.source != RELATION_EVENT_SOURCE
    ):
        raise ResourceAuthorityError("Private authority relation provenance is invalid.")
    expected = {
        "relation_id": relation.id,
        "relation_type": relation.relation_type,
        "weight": relation.weight,
        "schema_version": relation.schema_version,
        "participants": relation_participants_payload(participants),
    }
    if event.payload != freeze_json_like(expected):
        raise ResourceAuthorityError("Private authority relation contradicts its event.")


def require_local_identity_fact(
    identity: LocalIdentity,
    event: Event,
    ownership: Relation | None,
    ownership_event: Event | None,
) -> None:
    """Validate the singleton home binding after its private scope was proved."""
    if (
        event.id != identity.source_event_id
        or event.event_type != LOCAL_IDENTITY_EVENT_TYPE
        or event.source != IDENTITY_EVENT_SOURCE
        or event.actor_id != LOCAL_OPERATOR_BINDING
        or dict(event.payload) != identity.event_payload()
        or ownership is None
        or ownership.id != identity.ownership_relation_id
    ):
        raise LocalIdentityUnavailable("Local identity binding contradicts its event.")
    try:
        require_relation_fact(
            ownership,
            ownership_event,
            relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant("owner", RelationTargetType.BRANE, identity.principal_id, 1),
                RelationParticipant(
                    "space", RelationTargetType.BRANE, identity.private_space_id, 2
                ),
            ),
        )
        if ownership_event.sequence >= event.sequence:
            raise ResourceAuthorityError("Local identity precedes private ownership.")
    except ResourceAuthorityError:
        raise LocalIdentityUnavailable(
            "Local identity ownership provenance needs repair."
        ) from None
