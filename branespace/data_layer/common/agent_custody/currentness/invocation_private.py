"""Private ownership and full candidate selection beside an invocation graph.

Projection coordinates only locate canonical evidence. The native ownership
validator remains authoritative, and the inventory is the ordinary personal
reader's query rather than an expected-turn-only shortcut.
"""

from branespace.data_layer.common.agent_custody.turns.candidates import conversation_inventory_parts
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    ResourceAuthorityError,
    ResourceOwnership,
)

_OWNERSHIP_FIELDS = tuple(ResourceOwnership.__dataclass_fields__)


def private_ownership_parts(conversation_id, *, dialect, ownership_columns):
    native = _Native(dialect)
    bind, table = native.bind, native.table

    def bounded(query, maximum):
        if dialect == "sqlserver":
            return query.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        return query + (
            f" FETCH FIRST {maximum} ROWS ONLY" if dialect == "oracle" else f" LIMIT {maximum}"
        )

    ownership = (
        [
            f"iv_ownership AS (SELECT * FROM {table('resource_ownerships')} "
            f"WHERE resource_id={bind('iv_private_conversation')})"
        ],
        [
            "SELECT 'iv_ownership' AS record_role,resource_id AS record_key,0 AS record_position FROM iv_ownership"
        ],
        [f"iv_owner.{name} AS iv_owner_{name}" for name in _OWNERSHIP_FIELDS],
        [
            "LEFT JOIN iv_ownership iv_owner ON k.record_role='iv_ownership' AND iv_owner.resource_id=k.record_key"
        ],
        {"iv_private_conversation": conversation_id},
    )
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    candidate_hint = (
        "/*+ LEADING(p r) USE_NL(r) INDEX(p relation_participants_target_idx) INDEX(r) */ "
        if dialect == "oracle"
        else ""
    )
    graph_hint = (
        "/*+ LEADING(o n c r e p) USE_NL(n c r e p) "
        "INDEX(o) INDEX(n) INDEX(c) INDEX(r) INDEX(e) INDEX(p) */ "
        if dialect == "oracle"
        else ""
    )
    candidates = bounded(
        f"SELECT {candidate_hint}r.id FROM {table('relation_participants')} p {join} {table('relations')} r "
        "ON r.id=p.relation_id WHERE p.target_type='brane' AND p.role='resource' "
        f"AND p.target_id={bind('iv_private_conversation')} AND r.relation_type={bind('iv_ownership_kind')}",
        2,
    )
    fields = tuple(
        f"{alias}_{name}" for alias, names in ownership_columns.items() for name in names
    )
    selected = [
        f"{alias}.{name} AS {alias}_{name}"
        for alias, names in ownership_columns.items()
        for name in names
    ]
    graph = bounded(
        "SELECT "
        + graph_hint
        + ",".join(selected)
        + ",(SELECT COUNT(*) FROM iv_ownership_candidates) AS candidate_count,"
        "(SELECT MIN(id) FROM iv_ownership_candidates) AS candidate_id "
        f"FROM iv_ownership o JOIN {table('branes')} n ON n.id=o.resource_id "
        f"LEFT JOIN {table('events')} c ON c.id=n.source_event_id "
        f"LEFT JOIN {table('relations')} r ON r.id=o.ownership_relation_id "
        f"LEFT JOIN {table('events')} e ON e.id=o.source_event_id "
        f"LEFT JOIN {table('relation_participants')} p ON p.relation_id=r.id ORDER BY p.position",
        4,
    )
    fields += ("candidate_count", "candidate_id")
    facts = (
        [
            "iv_ownership_candidates AS (" + candidates + ")",
            "iv_ownership_graph AS (" + graph + ")",
        ],
        [
            "SELECT 'iv_ownership_graph' AS record_role,'1' AS record_key,COALESCE(p_position,0) "
            "AS record_position FROM iv_ownership_graph"
        ],
        [f"iv_owner_graph.{name} AS iv_owner_graph_{name}" for name in fields],
        [
            "LEFT JOIN iv_ownership_graph iv_owner_graph ON k.record_role='iv_ownership_graph' "
            "AND COALESCE(iv_owner_graph.p_position,0)=k.record_position"
        ],
        {"iv_ownership_kind": RESOURCE_OWNERSHIP_RELATION_TYPE},
    )
    return ownership, facts


def private_inventory_part(conversation_id, *, after_sequence, dialect):
    ctes, query, parameters = conversation_inventory_parts(
        conversation_id,
        dialect=dialect,
        after_sequence=after_sequence,
        before_sequence=None,
        limit=1,
        terminal=False,
    )
    return (
        [*ctes, "iv_private_candidate AS (" + query + ")"],
        [
            "SELECT 'iv_private_candidate' AS record_role,'1' AS record_key,0 AS record_position "
            "FROM iv_private_candidate"
        ],
        ["iv_candidate.turn_id AS iv_private_turn_id"],
        ["LEFT JOIN iv_private_candidate iv_candidate ON k.record_role='iv_private_candidate'"],
        parameters,
    )


def private_invocation_parts(request, *, dialect, ownership_columns):
    return (
        *private_ownership_parts(
            request.conversation_id, dialect=dialect, ownership_columns=ownership_columns
        ),
        private_inventory_part(
            request.conversation_id,
            dialect=dialect,
            after_sequence=request.accepted_event_sequence - 1,
        ),
    )


def decode_private_ownership(records, principal, *, reader, columns, with_resource=False):
    selected = tuple(row for row in records if row["record_role"] == "iv_ownership")
    if len(selected) > 1:
        raise ResourceAuthorityError("Resource ownership is ambiguous.")
    if not selected or (
        selected[0]["iv_owner_principal_id"],
        selected[0]["iv_owner_private_space_id"],
    ) != (principal.principal_id, principal.private_space_id):
        return (None, None) if with_resource else None
    ownership = ResourceOwnership(
        **{name: selected[0]["iv_owner_" + name] for name in _OWNERSHIP_FIELDS}
    )
    fields = tuple(f"{alias}_{name}" for alias, names in columns.items() for name in names)
    fields += ("candidate_count", "candidate_id")
    graph = sorted(
        (row for row in records if row["record_role"] == "iv_ownership_graph"),
        key=lambda row: row["record_position"],
    )
    resource = reader._require_ownership_records(
        ownership,
        [{name: row["iv_owner_graph_" + name] for name in fields} for row in graph],
    )
    return (ownership, resource) if with_resource else ownership
