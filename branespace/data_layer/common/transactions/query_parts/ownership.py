"""Canonical resource ownership from bounded projection and evidence rows."""

import json
from types import MappingProxyType

from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_FACT_COLUMNS = MappingProxyType(
    {
        "n": ("id", "brane_type", "source_event_id", "created_at"),
        "c": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
        "r": ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version"),
        "e": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
        "p": ("position", "role", "target_type", "target_id"),
    }
)
_FACT_SELECT = ",".join(
    f"{alias}.{name} AS {alias}_{name}" for alias, names in _FACT_COLUMNS.items() for name in names
)


def _fact_record(row, alias):
    return {name: row[alias + "_" + name] for name in _FACT_COLUMNS[alias]}


def require_ownership_records(ownership, records, *, decode_event) -> Brane:
    if (
        len(records) != 3
        or records[0]["candidate_count"] != 1
        or records[0]["candidate_id"] != ownership.ownership_relation_id
    ):
        raise ResourceAuthorityError("Resource ownership is ambiguous or unavailable.")
    first = records[0]
    resource = Brane(**_fact_record(first, "n"))
    created = None if first["c_id"] is None else decode_event(_fact_record(first, "c"))
    require_brane_fact(resource, created, brane_type=resource.brane_type)
    relation = Relation(
        **_fact_record(first, "r"),
        participants=tuple(RelationParticipant(**_fact_record(row, "p")) for row in records),
    )
    event = None if first["e_id"] is None else decode_event(_fact_record(first, "e"))
    require_relation_fact(
        relation,
        event,
        relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
        participants=(
            RelationParticipant("resource", RelationTargetType.BRANE, ownership.resource_id, 1),
            RelationParticipant("owner", RelationTargetType.BRANE, ownership.principal_id, 2),
            RelationParticipant("space", RelationTargetType.BRANE, ownership.private_space_id, 3),
        ),
    )
    if created.sequence >= event.sequence:
        raise ResourceAuthorityError("Resource ownership precedes its canonical resource.")
    return resource


def ownership_coordinates(ownership: ResourceOwnership) -> dict[str, str]:
    return {
        "resource_id": ownership.resource_id,
        "relation_id": ownership.ownership_relation_id,
        "event_id": ownership.source_event_id,
    }


def ownership_page_parameters(ownerships: tuple[ResourceOwnership, ...]) -> dict[str, str] | None:
    if (
        type(ownerships) is not tuple
        or len(ownerships) > 101
        or any(type(value) is not ResourceOwnership for value in ownerships)
        or len({value.resource_id for value in ownerships}) != len(ownerships)
    ):
        raise ResourceAuthorityError("Resource ownership page is invalid.")
    if not ownerships:
        return None
    return {
        "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
        "wanted": json.dumps([ownership_coordinates(value) for value in ownerships]),
    }


def require_ownership_page(
    reader, ownerships: tuple[ResourceOwnership, ...], *, observe, read
) -> tuple[Brane, ...]:
    """Group bounded evidence by resource and validate in the requested order."""
    grouped = {value.resource_id: [] for value in ownerships}
    records = observe(
        reader, participant="ownership", key=("ownership_graph", ownerships), read=read
    )
    for record in records:
        resource_id = record["n_id"]
        if resource_id not in grouped or len(grouped[resource_id]) >= 8:
            raise ResourceAuthorityError("Resource ownership evidence exceeds its bound.")
        grouped[resource_id].append(record)
    return tuple(
        reader._require_ownership_records(ownership, grouped[ownership.resource_id])
        for ownership in ownerships
    )


def require_ownership_selectors(
    resource_id: str, principal_scope: PrincipalScope, brane_type: str | None
) -> None:
    if (
        type(resource_id) is not str
        or type(principal_scope) is not PrincipalScope
        or brane_type is not None
        and (type(brane_type) is not str or not brane_type)
    ):
        raise ResourceAuthorityError("Private ownership selectors are invalid.")
    principal_scope.__post_init__()


def read_owned_resource(
    reader, resource_id: str, principal_scope: PrincipalScope, brane_type: str | None, *, observe
) -> ResourceOwnership | None:
    """Check the requested type against the observed ownership and resource pair."""
    from branespace.data_layer.common.agent_custody.turns.private_owner import (
        owned_resource_key,
    )
    from branespace.data_layer.common.agent_custody.turns.private_visit import (
        admitted_or_current_ownership,
    )

    facts = observe(
        reader,
        participant="ownership",
        key=owned_resource_key(reader, resource_id, principal_scope),
        read=lambda: admitted_or_current_ownership(reader, resource_id, principal_scope),
    )
    if facts is None:
        return None
    ownership, resource = facts
    if brane_type is not None and resource.brane_type != brane_type:
        raise ResourceAuthorityError("Private resource has a different brane type.")
    return ownership


def decode_owned_resource(records, *, reader) -> tuple[ResourceOwnership, Brane] | None:
    if not records:
        return None
    ownership = ResourceOwnership(
        **{name: records[0]["owned_" + name] for name in ResourceOwnership.__dataclass_fields__}
    )
    resource = reader._require_ownership_records(
        ownership,
        records if records[0]["n_id"] is not None else (),
    )
    return ownership, resource
