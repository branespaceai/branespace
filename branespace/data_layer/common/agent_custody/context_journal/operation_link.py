"""The exact adjacency, header, participants and creation of a Context operation."""

from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.persistence import CONVERSATION_CONTEXT_OPERATION
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.identity_facts import require_relation_fact

_HEADER = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_MEMBER = ("role", "target_type", "target_id", "position")
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def query_part(
    operation_id,
    *,
    dialect,
    table,
    bind,
    bounded,
    target_type=RelationTargetType.BRANE,
    relation_type=CONVERSATION_CONTEXT_OPERATION,
):
    relation, members, events = (
        table(name) for name in ("relations", "relation_participants", "events")
    )
    anchor, kind = bind("operation_anchor"), bind("operation_link_kind")
    if target_type not in (RelationTargetType.BRANE, RelationTargetType.EVENT):
        raise ValueError("Invalid Context link anchor.")
    if dialect == "sqlite":
        selected = (
            f"SELECT DISTINCT relation_id FROM {table('relation_adjacency')} WHERE "
            f"anchor_target_type='{target_type.value}' AND anchor_target_id={anchor} AND relation_type={kind}"
        )
    else:
        selected = (
            f"SELECT DISTINCT a.relation_id FROM {members} a JOIN {relation} r ON r.id=a.relation_id "
            f"JOIN {events} e ON e.id=r.source_event_id WHERE a.target_type='{target_type.value}' "
            f"AND a.target_id={anchor} "
            f"AND r.relation_type={kind} AND EXISTS (SELECT 1 FROM {members} p WHERE "
            "p.relation_id=a.relation_id AND p.position<>a.position)"
        )
    # SQL Server's TOP follows DISTINCT. Limiting the grouped identities also
    # retains multiple relations whose provenance has the same event sequence.
    selected = (
        selected.replace("SELECT DISTINCT", "SELECT DISTINCT TOP (2)", 1)
        if dialect == "sqlserver"
        else bounded(selected, 2)
    )
    keys = (
        "SELECT 'operation_link' AS record_role, l.relation_id AS record_key, "
        f"COALESCE(m.position,0) AS record_position FROM operation_links l LEFT JOIN {members} m "
        "ON m.relation_id=l.relation_id"
    )
    return (
        [f"operation_links AS ({selected})"],
        [keys],
        [
            *(f"ol.{name} AS link_{name}" for name in _HEADER),
            *(f"om.{name} AS member_{name}" for name in _MEMBER),
            *(f"oe.{name} AS link_event_{name}" for name in _EVENT),
        ],
        [
            f"LEFT JOIN {relation} ol ON k.record_role='operation_link' AND ol.id=k.record_key",
            f"LEFT JOIN {members} om ON om.relation_id=ol.id AND om.position=k.record_position",
            f"LEFT JOIN {events} oe ON oe.id=ol.source_event_id",
        ],
        dict(operation_anchor=operation_id, operation_link_kind=relation_type),
    )


def require_link(rows, conversation_id, operation_id, decode):
    members = sorted(
        (r for r in rows if r["record_role"] == "operation_link"),
        key=lambda r: r["record_position"],
    )
    if (
        len(members) != 2
        or len({r["record_key"] for r in members}) != 1
        or any(r["link_id"] != r["record_key"] or r["member_position"] is None for r in members)
    ):
        raise ResourceAuthorityError("Context operation is unavailable.")
    row = members[0]
    relation = Relation(
        **{key: row["link_" + key] for key in _HEADER},
        participants=tuple(
            RelationParticipant(**{key: item["member_" + key] for key in _MEMBER})
            for item in members
        ),
    )
    event = (
        None
        if row["link_event_id"] is None
        else decode({key: row["link_event_" + key] for key in _EVENT})
    )
    require_relation_fact(
        relation,
        event,
        relation_type=CONVERSATION_CONTEXT_OPERATION,
        participants=(
            RelationParticipant("conversation", RelationTargetType.BRANE, conversation_id, 1),
            RelationParticipant("operation", RelationTargetType.BRANE, operation_id, 2),
        ),
    )
