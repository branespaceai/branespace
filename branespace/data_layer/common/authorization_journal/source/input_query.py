"""Composable bounded SQL witnesses for approved OAuth source inputs.

Only scalar coordinates enter the key union. Canonical event payloads and
projection JSON are joined afterwards, including on Oracle where they are CLOBs.
The caller owns the coherent read phase and validates the supplied rows purely.
"""

from uuid import UUID, uuid5

from branespace.kernel.domain.substrate.connections import CONNECTION_CREATED_EVENT_TYPE
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_CONNECTION_RELATION
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENTS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENTS,
)

_EVENT_COLUMNS = (
    "id",
    "sequence",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)
_EVENT_ROLES = (
    "connection_head",
    "connection_creation",
    "registration_publication",
    "registration_head",
    "selection_publication",
    "selection_head",
    "source_head",
    "source_creation",
    "source_relation_event",
)
INPUT_COLUMNS = {
    **{f"input_{name}": _EVENT_COLUMNS for name in _EVENT_ROLES},
    "input_connection": (
        "connection_id",
        "display_name",
        "connection_type_id",
        "declaring_plugin_id",
        "connection_type_digest",
        "status",
        "settings_json",
        "secret_refs_json",
        "created_at",
        "updated_at",
        "disabled_at",
        "deleted_at",
    ),
    "input_registration_pointer": (
        "slot_digest",
        "revision",
        "registration_id",
        "record_digest",
        "last_event_id",
    ),
    "input_selection_pointer": (
        "slot_digest",
        "revision",
        "selection_id",
        "record_digest",
        "last_event_id",
    ),
    "input_source_projection": (
        "source_brane_id",
        "revision",
        "state",
        "content_json",
        "content_digest",
        "connection_id",
        "connection_created_event_id",
        "source_binding_digest",
        "source_event_id",
        "relation_event_id",
    ),
    "input_branes": ("id", "brane_type", "source_event_id", "created_at"),
    "input_relations": (
        "id",
        "relation_type",
        "source_event_id",
        "weight",
        "schema_version",
        "created_at",
    ),
    "input_participants": ("relation_id", "position", "role", "target_type", "target_id"),
    "input_adjacency": (
        "anchor_target_type",
        "anchor_target_id",
        "relation_type",
        "source_event_sequence",
        "relation_id",
        "peer_role",
        "peer_target_type",
        "peer_target_id",
        "relation_created_at",
        "source_event_id",
    ),
}
# All event roles share one outer join and one set of result columns.
ROLE_ALIASES = {
    role: "input_event" if role.removeprefix("input_") in _EVENT_ROLES else role
    for role in INPUT_COLUMNS
}

# Each union row carries one role. The other joined columns are padding;
# keep the complete columns consumed by that role's decoder, including NULLs.
_CATALOG_FIELDS = {
    **{
        role: tuple(f"{ROLE_ALIASES[role]}_{name}" for name in names)
        for role, names in INPUT_COLUMNS.items()
    },
    "catalog_coordinate": tuple(f"catalog_ev_{name}" for name in _EVENT_COLUMNS),
    "catalog_recipient": ("recipient_binding", "recipient_rejected"),
}


def catalog_source_rows(rows):
    result = []
    for row in rows:
        fields = _CATALOG_FIELDS.get(row["record_role"])
        if fields is None:
            result.append(row)  # Leave an unexpected role to the ordinary decoder.
        else:
            result.append(
                {
                    name: row[name]
                    for name in ("record_role", "record_key", "record_position", *fields)
                }
            )
    return tuple(result)


def _bounded(statement, maximum, dialect):
    if dialect == "sqlserver":
        return statement.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
    if dialect == "oracle":
        return statement + f" FETCH FIRST {maximum} ROWS ONLY"
    return statement + f" LIMIT {maximum}"


def _constant(statement, dialect):
    return statement + (" FROM dual" if dialect == "oracle" else "")


def _registration_identity(dialect):
    if dialect != "oracle":
        return "oauth_registration_id"
    # Exact expression of Oracle's existing unique registration-publication index.
    # Re-expressing it as an unindexed generic JSON predicate would scan history.
    return (
        "(CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration.published' "
        "THEN JSON_VALUE(payload_json, '$.registration_id.stringOnly()' RETURNING VARCHAR2(36)) END)"
    )


def _event_keys(name, statement):
    return f"input_{name}_keys AS ({statement})"


def _key(role, key, source=None, position="NULL", dialect="sqlite"):
    statement = f"SELECT '{role}' AS record_role,{key} AS record_key,{position} AS record_position"
    return statement + f" FROM {source}" if source else _constant(statement, dialect)


def _head_from_slots(name, kinds, maximum, dialect):
    literals = ",".join(f"'{kind}'" for kind in kinds)
    hint = "/*+ INDEX(events oauth_slot_head_idx) */ " if dialect == "oracle" else ""
    select = _bounded(
        f"SELECT {hint}id FROM events WHERE oauth_slot_digest=input_slot.slot_digest "
        f"AND event_type IN ({literals}) ORDER BY sequence DESC",
        maximum,
        dialect,
    )
    source = f"input_{name}_slots input_slot"
    if dialect == "oracle":
        # The redundant outer events join expanded into a full identity-index
        # scan. The bounded correlated select already supplies these same IDs.
        return f"SELECT input_hit.id FROM {source} CROSS APPLY ({select}) input_hit"
    if dialect == "mysql":
        return f"SELECT input_hit.id FROM {source} JOIN LATERAL ({select}) input_hit ON TRUE"
    return f"SELECT input_hit.id FROM {source} JOIN events input_hit ON input_hit.id IN ({select})"


def _graph_parts(roots, bind, dialect, parameters):
    branes = ["registration_id", "selection_id"]
    relations = ["registration_relation_id", "selection_relation_id"]
    if roots is not None:
        parameters["input_registration_relation_id"] = str(
            uuid5(UUID(roots.registration_id), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION)
        )
        parameters["input_selection_relation_id"] = str(
            uuid5(UUID(roots.selection_id), OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION)
        )
    if roots is not None and roots.source_id is not None:
        branes.append("source_id")
        relations.append("source_relation_id")
        parameters["input_source_relation_id"] = str(
            uuid5(UUID(roots.source_id), REMOTE_SOURCE_CONNECTION_RELATION)
        )
    brane_keys = " UNION ".join(
        _constant(f"SELECT {bind('input_' + name)} AS id", dialect) for name in branes
    )
    if roots is None:
        # Cold resource roots are learned inside this statement. Introducing
        # event IDs have an existing relation index and need no SQL UUIDv5
        # implementation. The pure graph decoder still requires the exact
        # UUIDv5 identities, evidence events and complete participant sets.
        hint = "/*+ INDEX(relations relations_source_event_idx) */ " if dialect == "oracle" else ""
        selected = _bounded(
            f"SELECT {hint}id FROM relations WHERE source_event_id=input_origin.id ORDER BY id",
            3,
            dialect,
        )
        origins = (
            "(SELECT id FROM input_registration_publication_keys UNION "
            "SELECT id FROM input_selection_publication_keys) input_origin"
        )
        relation_keys = (
            "SELECT input_relation.id FROM "
            + origins
            + (
                " JOIN LATERAL (" + selected + ") input_relation ON TRUE"
                if dialect == "mysql"
                else " CROSS APPLY (" + selected + ") input_relation"
                if dialect == "oracle"
                else " JOIN relations input_relation ON input_relation.id IN (" + selected + ")"
            )
        )
    else:
        relation_keys = " UNION ".join(
            _constant(f"SELECT {bind('input_' + name)} AS id", dialect) for name in relations
        )
    hint = "/*+ INDEX(relation_participants) */ " if dialect == "oracle" else ""
    positions = _bounded(
        f"SELECT {hint}position FROM relation_participants WHERE relation_id=input_relation.id "
        "ORDER BY position",
        3,
        dialect,
    )
    if dialect in ("mysql", "oracle"):
        participants = (
            "SELECT input_relation.id AS relation_id,input_participant.position "
            "FROM input_relation_keys input_relation "
            + ("JOIN LATERAL (" if dialect == "mysql" else "CROSS APPLY (")
            + positions
            + ") input_participant"
            + (" ON TRUE" if dialect == "mysql" else "")
        )
    else:
        participants = (
            "SELECT input_participant.relation_id,input_participant.position "
            "FROM input_relation_keys input_relation JOIN relation_participants input_participant "
            "ON input_participant.relation_id=input_relation.id AND input_participant.position IN ("
            + positions
            + ")"
        )
    ctes = [
        "input_brane_keys AS (" + brane_keys + ")",
        "input_relation_keys AS (" + relation_keys + ")",
        "input_participant_keys AS (" + participants + ")",
    ]
    keys = [
        _key("input_branes", "id", "input_brane_keys"),
        _key("input_relations", "id", "input_relation_keys"),
        _key("input_participants", "relation_id", "input_participant_keys", position="position"),
    ]
    joins = [
        "LEFT JOIN branes input_branes ON k.record_role='input_branes' "
        "AND input_branes.id=k.record_key",
        "LEFT JOIN relations input_relations ON k.record_role='input_relations' "
        "AND input_relations.id=k.record_key",
        "LEFT JOIN relation_participants input_participants ON k.record_role='input_participants' "
        "AND input_participants.relation_id=k.record_key "
        "AND input_participants.position=k.record_position",
    ]
    if dialect == "sqlite":
        ctes.append(
            "input_adjacency_keys AS (SELECT input_edge.rowid AS row_id,input_edge.relation_id "
            "FROM input_relation_keys input_relation JOIN relation_adjacency input_edge "
            "ON input_edge.rowid IN (SELECT rowid FROM relation_adjacency "
            "WHERE relation_id=input_relation.id ORDER BY rowid LIMIT 3))"
        )
        keys.append(
            _key("input_adjacency", "relation_id", "input_adjacency_keys", position="row_id")
        )
        joins.append(
            "LEFT JOIN relation_adjacency input_adjacency ON k.record_role='input_adjacency' "
            "AND input_adjacency.rowid=k.record_position "
            "AND input_adjacency.relation_id=k.record_key"
        )
    return ctes, keys, joins


def catalog_coordinate_parts(bind, dialect):
    """Add the exact connection lookup to a fresh source acquisition."""
    from branespace.data_layer.common.authorization_journal.ceremony.acquisition.connection_lookup import (
        reservation_sql,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
        OPERATION_RESERVED_EVENT,
    )

    connection = bind("input_connection_id")
    lookup = reservation_sql(
        dialect, bind("catalog_reserved"), connection, connection, ids_only=True
    )
    # The extra row selects the ordinary unbounded lookup for older, long-lived connections.
    return (
        ("catalog_reservations AS (" + _bounded(lookup, 33, dialect) + ")",),
        (_key("catalog_coordinate", "id", "catalog_reservations"),),
        tuple(f"ce.{name} AS catalog_ev_{name}" for name in _EVENT_COLUMNS),
        ("LEFT JOIN events ce ON k.record_role='catalog_coordinate' AND ce.id=k.record_key",),
        {"catalog_reserved": OPERATION_RESERVED_EVENT},
    )


def catalog_recipient_parts(bind, authorization_id):
    """Read the denial row for the same authorization's current binding."""
    return (
        (
            "catalog_recipient AS (SELECT h.authorization_id,h.binding_digest,CASE WHEN EXISTS "
            "(SELECT 1 FROM oauth_recipient_rejections r WHERE r.binding_digest=h.binding_digest) "
            "THEN h.binding_digest END AS rejected_digest FROM oauth_ceremony_heads h WHERE h.authorization_id="
            + bind("catalog_authorization")
            + " AND h.binding_digest IS NOT NULL)",
        ),
        (_key("catalog_recipient", "authorization_id", "catalog_recipient"),),
        ("cr.binding_digest AS recipient_binding", "cr.rejected_digest AS recipient_rejected"),
        (
            "LEFT JOIN catalog_recipient cr ON k.record_role='catalog_recipient' AND cr.authorization_id=k.record_key",
        ),
        {"catalog_authorization": authorization_id},
    )


def current_input_query_parts(roots, *, bind, dialect):
    """Return CTEs, scalar keys, outer columns/joins and named parameters.

    Projection/graph roots produce a key even when the row is missing: the pure
    decoder must reject the resulting NULL identity for each required witness.
    Event groups contain only actual canonical matches. Their strict cardinality
    and publication/currentness checks belong to that decoder.
    """
    return _input_query_parts(roots, bind=bind, dialect=dialect)


def binding_input_query_parts(*, bind, dialect):
    """Cold typed-resource inputs selected by the same statement's binding roots."""

    def selected(name):
        if name in {"input_connection_id", "input_registration_id", "input_selection_id"}:
            return "(SELECT " + name.removeprefix("input_") + " FROM resource_input_roots)"
        return bind(name)

    return _input_query_parts(None, bind=selected, dialect=dialect)


def _input_query_parts(roots, *, bind, dialect):
    if dialect not in {"sqlite", "postgresql", "oracle", "mysql", "sqlserver"}:
        raise ValueError("unsupported source-input SQL dialect")
    parameters = (
        {}
        if roots is None
        else {
            "input_connection_id": roots.connection_id,
            "input_registration_id": roots.registration_id,
            "input_selection_id": roots.selection_id,
        }
    )
    ctes = []
    for name, coordinate in (
        ("registration", _registration_identity(dialect)),
        ("selection", "oauth_selection_id"),
    ):
        ctes.append(
            _event_keys(
                name + "_publication",
                _bounded(
                    "SELECT id,oauth_slot_digest FROM events WHERE "
                    + coordinate
                    + "="
                    + bind("input_" + name + "_id")
                    + " ORDER BY sequence",
                    2,
                    dialect,
                ),
            )
        )
        ctes.append(
            f"input_{name}_slots AS (SELECT DISTINCT oauth_slot_digest AS slot_digest "
            f"FROM input_{name}_publication_keys)"
        )
    connection_hint = (
        "/*+ INDEX(events oauth_connection_head_idx) */ " if dialect == "oracle" else ""
    )
    ctes.extend(
        (
            _event_keys(
                "registration_head",
                _head_from_slots(
                    "registration",
                    REGISTRATION_EVENTS,
                    3,
                    dialect,
                ),
            ),
            _event_keys(
                "selection_head", _head_from_slots("selection", SELECTION_EVENTS, 2, dialect)
            ),
            _event_keys(
                "connection_head",
                _bounded(
                    "SELECT id FROM events WHERE oauth_connection_id="
                    + bind("input_connection_id")
                    + " ORDER BY sequence DESC",
                    1,
                    dialect,
                ),
            ),
            _event_keys(
                "connection_creation",
                _bounded(
                    f"SELECT {connection_hint}id FROM events WHERE oauth_connection_id="
                    + bind("input_connection_id")
                    + " AND event_type='"
                    + CONNECTION_CREATED_EVENT_TYPE
                    + "' ORDER BY sequence",
                    2,
                    dialect,
                ),
            ),
        )
    )
    event_roles = list(_EVENT_ROLES[:6])
    keys = [
        _key("input_connection", bind("input_connection_id"), dialect=dialect),
        _key("input_registration_pointer", "slot_digest", "input_registration_slots"),
        _key("input_selection_pointer", "slot_digest", "input_selection_slots"),
    ]
    joins = [
        "LEFT JOIN connections input_connection ON k.record_role='input_connection' "
        "AND input_connection.connection_id=k.record_key",
        "LEFT JOIN external_authorization_registration_slots input_registration_pointer "
        "ON k.record_role='input_registration_pointer' "
        "AND input_registration_pointer.slot_digest=k.record_key",
        "LEFT JOIN external_authorization_registration_selection_slots input_selection_pointer "
        "ON k.record_role='input_selection_pointer' AND input_selection_pointer.slot_digest=k.record_key",
    ]
    roles = set(INPUT_COLUMNS) - {"input_source_projection", "input_adjacency"}
    if roots is not None and roots.source_id is not None:
        parameters["input_source_id"] = roots.source_id
        event_roles.extend(_EVENT_ROLES[6:])
        ctes.extend(
            (
                _event_keys(
                    "source_head",
                    _bounded(
                        "SELECT id FROM events WHERE remote_source_id="
                        + bind("input_source_id")
                        + " ORDER BY sequence DESC",
                        4,
                        dialect,
                    ),
                ),
                _event_keys(
                    "source_creation",
                    _bounded(
                        "SELECT id FROM events WHERE remote_source_id="
                        + bind("input_source_id")
                        + " ORDER BY sequence",
                        1,
                        dialect,
                    ),
                ),
                _event_keys(
                    "source_relation_event",
                    "SELECT relation_event_id AS id FROM agent_tool_remote_sources "
                    "WHERE source_brane_id=" + bind("input_source_id"),
                ),
            )
        )
        keys.append(_key("input_source_projection", bind("input_source_id"), dialect=dialect))
        joins.append(
            "LEFT JOIN agent_tool_remote_sources input_source_projection "
            "ON k.record_role='input_source_projection' "
            "AND input_source_projection.source_brane_id=k.record_key"
        )
        roles.add("input_source_projection")
    else:
        roles.difference_update("input_" + name for name in _EVENT_ROLES[6:])
    keys.extend(_key("input_" + name, "id", "input_" + name + "_keys") for name in event_roles)
    literals = ",".join(f"'input_{name}'" for name in event_roles)
    joins.append(
        f"LEFT JOIN events input_event ON k.record_role IN ({literals}) "
        "AND input_event.id=k.record_key"
    )
    graph_ctes, graph_keys, graph_joins = _graph_parts(roots, bind, dialect, parameters)
    ctes.extend(graph_ctes)
    keys.extend(graph_keys)
    joins.extend(graph_joins)
    if dialect == "sqlite":
        roles.add("input_adjacency")
    aliases = {}
    for role, names in INPUT_COLUMNS.items():
        if role in roles:
            aliases[ROLE_ALIASES[role]] = names
    columns = [
        f"{alias}.{name} AS {alias}_{name}" for alias, names in aliases.items() for name in names
    ]
    if dialect == "postgresql":
        # Standalone input reads begin with several absent ordinal values.
        # PostgreSQL otherwise resolves that left-associative union to text
        # before reaching the numeric participant positions.
        keys = [
            key.replace("NULL AS record_position", "CAST(NULL AS BIGINT) AS record_position")
            for key in keys
        ]
    return ctes, keys, columns, joins, parameters
