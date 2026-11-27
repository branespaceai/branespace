"""Bounded acquisition of normalized ceremony rows and canonical witnesses.

The caller owns a coherent storage snapshot. Shared fragments union scalar keys
before canonical payload joins; MySQL and SQL Server acquire finite facts in direct
table stages to bound native metadata expansion. No authorization history,
permission decision or recursive ancestry is read.
"""

import re
from collections import Counter
from collections.abc import Mapping

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    REQUESTED,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENTS,
    OPERATION_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    identity,
)

_STATE = "oauth_ceremony_projection_state"
_MAX_OPERATIONS = 10
# Ten roots, their finite entities/local paths, exact pointer witnesses and
# reservation-only witnesses for the actors of those paths fit within this cap.
_MAX_ROWS = 2048
_EVENT_COLUMNS = (
    "id",
    "sequence",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)
_ALIASES = {table: f"p{index}" for index, table in enumerate(schema.COLUMNS)}
_ROOTS = (
    "initial_operation_id",
    "latest_operation_id",
    "binding_operation_id",
    "lease_operation_id",
    "lifecycle_operation_id",
    "current_disconnect_operation_id",
)
_PER_OPERATION = {schema.APPROVAL: 2, schema.EFFECT: 4, schema.CUSTODY: 2}
_PATHS = {
    schema.OPERATION: (7, frozenset(OPERATION_EVENTS)),
    schema.APPROVAL: (3, frozenset((APPROVAL_TRANSITIONED_EVENT,))),
    schema.EFFECT: (3, frozenset(EFFECT_EVENT_FIELDS)),
    schema.CUSTODY: (7, frozenset((CUSTODY_RESERVED, CUSTODY_OBSERVED))),
}
_GRAPH_COLUMNS = {
    "connection_events": ("id", "sequence", "event_type", "source", "payload_json"),
    "branes": ("id", "brane_type", "source_event_id", "created_at"),
    "relations": (
        "id",
        "relation_type",
        "source_event_id",
        "weight",
        "schema_version",
        "created_at",
    ),
    "participants": ("relation_id", "position", "role", "target_type", "target_id"),
    "adjacency": (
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
_GRAPH_ALIASES = {name: f"g{index}" for index, name in enumerate(_GRAPH_COLUMNS)}


def _bound(statement, count, dialect):
    if dialect == "sqlserver":
        return statement.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
    if dialect == "oracle":
        return statement + f" FETCH FIRST {count} ROWS ONLY"
    return statement + f" LIMIT {count}"


def _json_field(dialect, field):
    if field not in {"operation_id", "validation_fact_digest"}:
        raise AuthorizationCeremonyUnavailable
    if dialect == "postgresql":
        return f"(payload_json::jsonb->>'{field}') COLLATE \"C\""
    if dialect == "mysql":
        return f"JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.{field}')) COLLATE utf8mb4_0900_bin"
    if dialect == "oracle":
        length = 36 if field == "operation_id" else 71
        return f"JSON_VALUE(payload_json,'$.{field}.stringOnly()' RETURNING VARCHAR2({length}) NULL ON ERROR)"
    if dialect == "sqlserver":
        return f"JSON_VALUE(payload_json,'$.{field}') COLLATE Latin1_General_100_BIN2"
    return f"json_extract(payload_json,'$.{field}')"


def _entity_rows(table, count, dialect):
    key = schema.PRIMARY_KEYS[table]
    if dialect == "mysql":
        return (
            f"SELECT r.* FROM operations o JOIN LATERAL (SELECT * FROM {table} "
            f"WHERE operation_id=o.operation_id ORDER BY {key} LIMIT {count + 1}) r ON TRUE"
        )
    selected = _bound(
        f"SELECT {key} FROM {table} WHERE operation_id=o.operation_id ORDER BY {key}",
        count + 1,
        dialect,
    )
    return f"SELECT r.* FROM {table} r JOIN operations o ON r.{key} IN ({selected})"


def _mysql_columns_as_rows(table, columns, name):
    # Read each finite CTE once. A UNION arm per column repeatedly expands its
    # entire dependency tree in MySQL before materialization is considered.
    positions = " UNION ALL ".join(f"SELECT {number} AS position" for number in range(len(columns)))
    value = (
        "CASE p.position "
        + " ".join(f"WHEN {number} THEN r.{column}" for number, column in enumerate(columns))
        + " END"
    )
    return (
        f"SELECT {value} AS {name} FROM {table} r CROSS JOIN ({positions}) p "
        f"WHERE {value} IS NOT NULL"
    )


def _graph_parts(dialect):
    """Exact introducing-event graph probes; never enumerate authorization neighbors."""
    connection = (
        "SELECT id FROM events WHERE oauth_connection_id=h.connection_id AND event_type='"
        + CONNECTION_CREATED_EVENT_TYPE
        + "' ORDER BY sequence"
    )
    relations = "SELECT id FROM relations WHERE source_event_id=s.id ORDER BY id"
    participants = "SELECT relation_id,position FROM relation_participants WHERE relation_id=r.id ORDER BY position"
    if dialect == "mysql":
        connection = (
            "SELECT e.id FROM head h JOIN LATERAL ("
            + _bound(connection, 2, dialect)
            + ") e ON TRUE"
        )
        relations = (
            "SELECT r.id FROM graph_relation_sources s JOIN LATERAL ("
            + _bound(relations, 3, dialect)
            + ") r ON TRUE"
        )
        participants = (
            "SELECT p.relation_id,p.position FROM graph_relation_keys r JOIN LATERAL ("
            + _bound(participants, 3, dialect)
            + ") p ON TRUE"
        )
    elif dialect == "oracle":
        # Acquire each indexed prefix directly. Correlated IN/FETCH makes
        # Oracle expand these graph probes through the whole evidence query.
        # Keep the same ordering and overflow witnesses in the same snapshot.
        connection = (
            "SELECT e.id FROM head h CROSS APPLY (" + _bound(connection, 2, dialect) + ") e"
        )
        relations = (
            "SELECT r.id FROM graph_relation_sources s CROSS APPLY ("
            + _bound(relations, 3, dialect)
            + ") r"
        )
        participants = (
            "SELECT p.relation_id,p.position FROM graph_relation_keys r CROSS APPLY ("
            + _bound(participants, 3, dialect)
            + ") p"
        )
    else:
        connection = (
            "SELECT e.id FROM head h JOIN events e ON e.id IN ("
            + _bound(connection, 2, dialect)
            + ")"
        )
        relations = (
            "SELECT r.id FROM graph_relation_sources s JOIN relations r ON r.id IN ("
            + _bound(relations, 3, dialect)
            + ")"
        )
        positions = _bound(
            "SELECT position FROM relation_participants WHERE relation_id=r.id ORDER BY position",
            3,
            dialect,
        )
        participants = (
            "SELECT p.relation_id,p.position FROM graph_relation_keys r JOIN relation_participants p "
            "ON p.relation_id=r.id AND p.position IN (" + positions + ")"
        )
    ctes = [
        "graph_connection_keys AS (" + connection + ")",
        "graph_brane_keys AS (SELECT authorization_id AS id FROM head UNION "
        "SELECT operation_id AS id FROM operations UNION SELECT approval_id AS id FROM approvals UNION "
        "SELECT effect_id AS id FROM effects UNION SELECT custody_id AS id FROM custody UNION "
        "SELECT e.oauth_ceremony_subject_id AS id FROM disconnects d JOIN events e ON e.id=d.request_event_id)",
        "graph_relation_sources AS (SELECT reservation_event_id AS id FROM operations UNION "
        "SELECT reservation_event_id AS id FROM effects UNION SELECT request_event_id AS id FROM disconnects)",
        "graph_relation_keys AS (" + relations + ")",
        "graph_participant_keys AS (" + participants + ")",
    ]
    keys = [
        "SELECT 'g0' AS record_role,id AS record_key,NULL AS record_position FROM graph_connection_keys",
        "SELECT 'g1' AS record_role,id AS record_key,NULL AS record_position FROM graph_brane_keys",
        "SELECT 'g2' AS record_role,id AS record_key,NULL AS record_position FROM graph_relation_keys",
        "SELECT 'g3' AS record_role,relation_id AS record_key,position AS record_position "
        "FROM graph_participant_keys",
    ]
    joins = [
        "LEFT JOIN events g0 ON k.record_role='g0' AND g0.id=k.record_key",
        "LEFT JOIN branes g1 ON k.record_role='g1' AND g1.id=k.record_key",
        "LEFT JOIN relations g2 ON k.record_role='g2' AND g2.id=k.record_key",
        "LEFT JOIN relation_participants g3 ON k.record_role='g3' AND g3.relation_id=k.record_key "
        "AND g3.position=k.record_position",
    ]
    names = tuple(_GRAPH_COLUMNS)[:-1]
    if dialect == "sqlite":
        ctes.append(
            "graph_adjacency_keys AS (SELECT a.rowid AS row_id,a.relation_id FROM graph_relation_keys r "
            "JOIN relation_adjacency a ON a.rowid IN (SELECT rowid FROM relation_adjacency "
            "WHERE relation_id=r.id ORDER BY rowid LIMIT 3))"
        )
        keys.append(
            "SELECT 'g4' AS record_role,relation_id AS record_key,row_id AS record_position "
            "FROM graph_adjacency_keys"
        )
        joins.append(
            "LEFT JOIN relation_adjacency g4 ON k.record_role='g4' AND g4.rowid=k.record_position "
            "AND g4.relation_id=k.record_key"
        )
        names = tuple(_GRAPH_COLUMNS)
    columns = [
        f"{_GRAPH_ALIASES[name]}.{column} AS {_GRAPH_ALIASES[name]}_{column}"
        for name in names
        for column in _GRAPH_COLUMNS[name]
    ]
    return ctes, keys, columns, joins


def _target(authorization_id, operation_id, connection_id, profile_id, bind, parameters):
    if authorization_id is not None:
        identity(authorization_id)
        if connection_id is not None or profile_id is not None:
            raise AuthorizationCeremonyUnavailable
        parameters["authorization_id"] = authorization_id
        # A missing head still gets an independent canonical-tail check.
        return (
            f"SELECT {bind('authorization_id')} AS authorization_id FROM {_STATE} WHERE singleton=1"
        )
    if connection_id is not None or profile_id is not None:
        validate_connection_id(connection_id)
        if not isinstance(profile_id, str) or not 1 <= len(profile_id) <= 256:
            raise AuthorizationCeremonyUnavailable
        parameters.update(connection_id=connection_id, profile_id=profile_id)
        return (
            f"SELECT authorization_id FROM {schema.HEAD} WHERE connection_id={bind('connection_id')} "
            f"AND authorization_profile_id={bind('profile_id')}"
        )
    if "binding_digest" in parameters:
        return (
            f"SELECT authorization_id FROM {schema.HEAD} "
            f"WHERE binding_digest={bind('binding_digest')}"
        )
    for field, table in (
        ("operation_id", schema.OPERATION),
        ("effect_id", schema.EFFECT),
        ("custody_id", schema.CUSTODY),
    ):
        if field in parameters:
            return f"SELECT authorization_id FROM {table} WHERE {field}={bind(field)}"
    raise AuthorizationCeremonyUnavailable


def _parts(target, parameters, bind, dialect):
    ctes = [f"projection_state AS (SELECT * FROM {_STATE} WHERE singleton=1)"]
    root_keys = []
    if "connection_id" in parameters:
        statement = _bound(
            "SELECT id FROM events WHERE oauth_ceremony_connection_id="
            + bind("connection_id")
            + " AND oauth_ceremony_profile_id="
            + bind("profile_id")
            + " ORDER BY sequence",
            2,
            dialect,
        )
        ctes.append("root_connection AS (" + statement + ")")
        root_keys.append("SELECT id FROM root_connection")
    for field in ("operation_id", "effect_id", "custody_id"):
        if field in parameters:
            statement = _bound(
                "SELECT id FROM events WHERE oauth_ceremony_subject_id="
                + bind(field)
                + " ORDER BY sequence",
                1,
                dialect,
            )
            name = "root_" + field
            ctes.append(name + " AS (" + statement + ")")
            root_keys.append("SELECT id FROM " + name)
    if root_keys:
        ctes.append("root_keys AS (" + " UNION ".join(root_keys) + ")")
        ctes.append("root_events AS (SELECT e.* FROM events e JOIN root_keys k ON e.id=k.id)")
    ctes.extend(
        [
            f"target AS ({target})",
            f"head AS (SELECT h.* FROM {schema.HEAD} h JOIN target t ON h.authorization_id=t.authorization_id)",
            f"current_validation AS (SELECT v.* FROM {schema.VALIDATION} v JOIN head h "
            "ON v.validation_digest=h.current_validation_digest)",
        ]
    )
    roots = [
        f"SELECT {column} AS operation_id FROM head WHERE {column} IS NOT NULL" for column in _ROOTS
    ]
    if dialect == "mysql":
        roots = [_mysql_columns_as_rows("head", _ROOTS, "operation_id")]
    roots.append("SELECT operation_id FROM current_validation")
    if "operation_id" in parameters:
        roots.append(f"SELECT {bind('operation_id')} AS operation_id FROM head")
    if "effect_id" in parameters:
        roots.append(
            f"SELECT operation_id FROM {schema.EFFECT} WHERE effect_id={bind('effect_id')}"
        )
    selected_custody = ""
    if "custody_id" in parameters:
        selected_custody = (
            f" UNION SELECT custody_id FROM {schema.CUSTODY} WHERE custody_id={bind('custody_id')}"
        )
    ctes.extend(
        (
            "operation_keys AS (" + " UNION ".join(roots) + ")",
            f"operations AS (SELECT o.* FROM {schema.OPERATION} o "
            "WHERE o.operation_id IN (SELECT operation_id FROM operation_keys))",
            "lifecycle_prior_pointer AS (SELECT e.* FROM operations o JOIN head h "
            "ON h.lifecycle_operation_id=o.operation_id JOIN events e ON e.id=o.prior_pointer_event_id)",
            "approvals AS (" + _entity_rows(schema.APPROVAL, 2, dialect) + ")",
            "effects AS (" + _entity_rows(schema.EFFECT, 4, dialect) + ")",
            "owned_custody AS (" + _entity_rows(schema.CUSTODY, 2, dialect) + ")",
            "custody_keys AS (SELECT custody_id FROM owned_custody UNION "
            "SELECT prior_custody_id FROM operations WHERE prior_custody_id IS NOT NULL UNION "
            "SELECT current_custody_id FROM head WHERE current_custody_id IS NOT NULL UNION "
            "SELECT e.oauth_ceremony_subject_id FROM head h JOIN events e ON e.id=h.last_event_id "
            "WHERE e.oauth_ceremony_authorization_id=h.authorization_id "
            f"AND e.event_type IN ('{CUSTODY_RESERVED}','{CUSTODY_OBSERVED}')"
            + selected_custody
            + ")",
            f"custody AS (SELECT c.* FROM {schema.CUSTODY} c "
            "WHERE c.custody_id IN (SELECT custody_id FROM custody_keys))",
            f"validation_keys AS (SELECT v.validation_digest FROM {schema.VALIDATION} v "
            "JOIN operations o ON v.operation_id=o.operation_id UNION SELECT "
            + _json_field(dialect, "validation_fact_digest")
            + " AS validation_digest FROM lifecycle_prior_pointer)",
            f"validations AS (SELECT v.* FROM {schema.VALIDATION} v "
            "WHERE v.validation_digest IN (SELECT validation_digest FROM validation_keys))",
            f"quarantines AS (SELECT q.* FROM {schema.QUARANTINE} q "
            "JOIN operations o ON q.operation_id=o.operation_id)",
            f"disconnects AS (SELECT d.* FROM {schema.DISCONNECT} d "
            "JOIN operation_keys o ON d.operation_id=o.operation_id)",
        )
    )
    names = dict(
        zip(
            schema.COLUMNS,
            (
                "head",
                "operations",
                "approvals",
                "effects",
                "custody",
                "validations",
                "quarantines",
                "disconnects",
            ),
            strict=True,
        )
    )
    paths = []
    for table, (limit, _) in _PATHS.items():
        key = schema.PRIMARY_KEYS[table]
        if dialect == "mysql":
            paths.append(
                f"SELECT e.id FROM {names[table]} r JOIN LATERAL (SELECT id FROM events "
                f"WHERE oauth_ceremony_subject_id=r.{key} ORDER BY sequence LIMIT {limit + 1}) e ON TRUE"
            )
            continue
        selected = _bound(
            f"SELECT id FROM events WHERE oauth_ceremony_subject_id=r.{key} ORDER BY sequence",
            limit + 1,
            dialect,
        )
        if dialect == "oracle":
            # The correlated IN/FETCH plan can exhaust local token-completion
            # deadlines. APPLY acquires the same finite ordered prefix directly,
            # including the overflow sentinel.
            paths.append(f"SELECT e.id FROM {names[table]} r CROSS APPLY ({selected}) e")
        else:
            paths.append(f"SELECT e.id FROM {names[table]} r JOIN events e ON e.id IN ({selected})")
    ctes.append("paths AS (" + " UNION ".join(paths) + ")")
    evidence = ["SELECT id FROM paths"]
    if root_keys:
        evidence.append("SELECT id FROM root_keys")
    for table, name in names.items():
        if dialect == "mysql":
            evidence.append(_mysql_columns_as_rows(name, schema.EVENT_COLUMNS[table], "id"))
        else:
            evidence.extend(
                f"SELECT {column} AS id FROM {name} WHERE {column} IS NOT NULL"
                for column in schema.EVENT_COLUMNS[table]
            )
    ctes.extend(
        (
            "evidence_keys AS (" + " UNION ".join(evidence) + ")",
            "evidence AS (SELECT e.* FROM events e JOIN evidence_keys k ON e.id=k.id)",
            "actor_keys AS (SELECT DISTINCT "
            + _json_field(dialect, "operation_id")
            + " AS operation_id FROM evidence)",
        )
    )
    actor_event = _bound(
        "SELECT id FROM events WHERE oauth_ceremony_subject_id=a.operation_id ORDER BY sequence",
        1,
        dialect,
    )
    if dialect == "mysql":
        ctes.append(
            "actor_events AS (SELECT e.id FROM actor_keys a JOIN LATERAL (SELECT id FROM events "
            "WHERE oauth_ceremony_subject_id=a.operation_id ORDER BY sequence LIMIT 1) e ON TRUE)"
        )
    elif dialect == "oracle":
        ctes.append(
            "actor_events AS (SELECT e.id FROM actor_keys a CROSS APPLY (" + actor_event + ") e)"
        )
    else:
        ctes.append(
            "actor_events AS (SELECT e.id FROM actor_keys a JOIN events e ON e.id IN ("
            + actor_event
            + "))"
        )
    tail = _bound(
        "SELECT id FROM events WHERE "
        "oauth_ceremony_authorization_id=t.authorization_id ORDER BY sequence DESC",
        1,
        dialect,
    )
    if dialect == "mysql":
        ctes.append(
            "canonical_tail AS (SELECT e.id FROM target t JOIN LATERAL (" + tail + ") e ON TRUE)"
        )
    elif dialect == "oracle":
        # Like the ordered subject witnesses above, the correlated IN/FETCH
        # form can hold a renewal writer past the native admission budget.
        # Acquire the same single latest event directly, without a second join.
        ctes.append("canonical_tail AS (SELECT e.id FROM target t CROSS APPLY (" + tail + ") e)")
    else:
        ctes.append(
            "canonical_tail AS (SELECT e.id FROM target t JOIN events e ON e.id IN (" + tail + "))"
        )
    keys = [
        "SELECT 'state' AS record_role,'1' AS record_key FROM projection_state",
        "SELECT 'target' AS record_role,authorization_id AS record_key FROM target",
        "SELECT 'event' AS record_role,id AS record_key FROM evidence_keys",
        "SELECT 'event' AS record_role,id AS record_key FROM actor_events",
        "SELECT 'tail' AS record_role,id AS record_key FROM canonical_tail",
    ]
    if root_keys:
        # Canonical roots are independent locator witnesses. Do not make every
        # selected-head dependency reopen their event tables. A missing or
        # disagreeing canonical identity still enters the exact same target
        # set in the decoder and fails; an agreeing identity needs no extra row.
        keys.append(
            "SELECT 'root_target' AS record_role,r.oauth_ceremony_authorization_id AS record_key "
            "FROM root_events r WHERE r.oauth_ceremony_authorization_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM target t "
            "WHERE t.authorization_id=r.oauth_ceremony_authorization_id)"
        )
    keys.extend(
        f"SELECT '{_ALIASES[table]}' AS record_role,{schema.PRIMARY_KEYS[table]} AS record_key FROM {name}"
        for table, name in names.items()
    )
    keys = [key.replace(" FROM ", ",NULL AS record_position FROM ", 1) for key in keys]
    graph_ctes, graph_keys, graph_columns, graph_joins = _graph_parts(dialect)
    ctes.extend(graph_ctes)
    keys.extend(graph_keys)
    if dialect == "postgresql":
        # PostgreSQL resolves chained UNIONs pairwise. Two initial unknown NULL
        # columns become text before a later participant contributes an integer.
        keys = [
            key.replace("NULL AS record_position", "CAST(NULL AS BIGINT) AS record_position")
            for key in keys
        ]
    columns = [
        "k.record_role",
        "k.record_key",
        "k.record_position",
        "s.singleton AS marker_singleton",
        "s.format_version AS marker_version",
        "s.complete AS marker_complete",
    ]
    joins = ["LEFT JOIN projection_state s ON k.record_role='state'"]
    for table, alias in _ALIASES.items():
        columns.extend(f"{alias}.{column} AS {alias}_{column}" for column in schema.COLUMNS[table])
        joins.append(
            f"LEFT JOIN {table} {alias} ON k.record_role='{alias}' "
            f"AND {alias}.{schema.PRIMARY_KEYS[table]}=k.record_key"
        )
    columns.extend(f"e.{column} AS event_{column}" for column in _EVENT_COLUMNS)
    joins.append("LEFT JOIN events e ON k.record_role IN ('event','tail') AND e.id=k.record_key")
    columns.extend(graph_columns)
    joins.extend(graph_joins)
    if dialect in {"sqlite", "postgresql", "mysql"}:
        # These CTEs contain only the finite selected closure. Keep the planner
        # from expanding its parent probes separately for every evidence role.
        materialized = {
            "target",
            "head",
            "operations",
            "approvals",
            "effects",
            "custody",
            "validations",
            "quarantines",
            "disconnects",
            "evidence",
            "graph_relation_keys",
        }
        if dialect == "mysql":
            # MySQL has no AS MATERIALIZED syntax. LIMIT prevents derived/CTE
            # merging; without it repeated references expand the finite graph
            # exponentially during planning. The overflow row retains the
            # acquisition's fail-closed bound rather than truncating valid facts.
            ctes = [
                cte[:-1] + f" LIMIT {_MAX_ROWS + 1})"
                if re.search(r" LIMIT [0-9]+\)$", cte) is None
                else cte
                for cte in ctes
            ]
        else:
            ctes = [
                cte.replace(" AS (", " AS MATERIALIZED (", 1)
                if cte.split(" ", 1)[0] in materialized
                else cte
                for cte in ctes
            ]
    return tuple(ctes), tuple(keys), tuple(columns), tuple(joins), parameters


def _unpack(records, event):
    rows = {table: {} for table in schema.COLUMNS}
    events, seen, targets, tails = {}, set(), set(), set()
    root_targets = set()
    marker = False
    aliases = {alias: table for table, alias in _ALIASES.items()}
    graph_aliases = {alias: name for name, alias in _GRAPH_ALIASES.items()}
    graph_facts = {name: [] for name in _GRAPH_COLUMNS}
    for record in records:
        role, key = record["record_role"], record["record_key"]
        position = record["record_position"]
        if (role, key, position) in seen:
            raise AuthorizationCeremonyUnavailable
        seen.add((role, key, position))
        if role not in {"g3", "g4"} and position is not None:
            raise AuthorizationCeremonyUnavailable
        if role == "state":
            values = tuple(
                record[name] for name in ("marker_singleton", "marker_version", "marker_complete")
            )
            if key != "1" or values != (1, 1, 1) or any(type(value) is not int for value in values):
                raise AuthorizationCeremonyUnavailable
            marker = True
        elif role == "target":
            identity(key)
            targets.add(key)
        elif role == "root_target":
            identity(key)
            root_targets.add(key)
        elif role in ("event", "tail"):
            fact = event({column: record["event_" + column] for column in _EVENT_COLUMNS})
            if type(fact) is not Event or fact.id != key or (key in events and events[key] != fact):
                raise AuthorizationCeremonyUnavailable
            events[key] = fact
            if role == "tail":
                tails.add(key)
        elif role in aliases:
            table = aliases[role]
            row = {column: record[role + "_" + column] for column in schema.COLUMNS[table]}
            if row[schema.PRIMARY_KEYS[table]] != key:
                raise AuthorizationCeremonyUnavailable
            rows[table][key] = row
        elif role in graph_aliases:
            name = graph_aliases[role]
            row = {column: record[role + "_" + column] for column in _GRAPH_COLUMNS[name]}
            if row["relation_id" if name in {"participants", "adjacency"} else "id"] != key:
                raise AuthorizationCeremonyUnavailable
            if name == "participants" and row["position"] != position:
                raise AuthorizationCeremonyUnavailable
            graph_facts[name].append(row)
        else:
            raise AuthorizationCeremonyUnavailable
    if targets.intersection(root_targets):
        raise AuthorizationCeremonyUnavailable
    targets.update(root_targets)
    if not marker or len(targets) > 1 or len(tails) > 1:
        raise AuthorizationCeremonyUnavailable
    return (
        rows,
        events,
        targets,
        tails,
        {name: tuple(values) for name, values in graph_facts.items()},
    )


def _check(rows, events, targets, tails, authorization_id, parameters):
    heads = rows[schema.HEAD]
    if not heads:
        if events or tails or any(rows.values()) or (targets and authorization_id is None):
            raise AuthorizationCeremonyUnavailable
        return
    if len(heads) != 1 or set(heads) != targets:
        raise AuthorizationCeremonyUnavailable
    head = next(iter(heads.values()))
    auth = head["authorization_id"]
    if (
        (authorization_id is not None and auth != authorization_id)
        or head["complete"] != 1
        or type(head["complete"]) is not int
    ):
        raise AuthorizationCeremonyUnavailable
    if tails != {head["last_event_id"]}:
        raise AuthorizationCeremonyUnavailable
    if "binding_digest" in parameters and head["binding_digest"] != parameters["binding_digest"]:
        raise AuthorizationCeremonyUnavailable
    if "connection_id" in parameters:
        initial = [
            fact
            for fact in events.values()
            if fact.event_type == OPERATION_RESERVED_EVENT
            and fact.payload.get("lease_generation") == 1
        ]
        if (
            len(initial) != 1
            or initial[0].payload.get("operation_id") != head["initial_operation_id"]
            or (head["connection_id"], head["authorization_profile_id"])
            != (parameters["connection_id"], parameters["profile_id"])
        ):
            raise AuthorizationCeremonyUnavailable
    for table, records in rows.items():
        for row in records.values():
            if row["authorization_id"] != auth:
                raise AuthorizationCeremonyUnavailable
            if any(
                row[field] is not None and row[field] not in events
                for field in schema.EVENT_COLUMNS[table]
            ):
                raise AuthorizationCeremonyUnavailable
    operations = rows[schema.OPERATION]
    for field, table in (
        ("operation_id", schema.OPERATION),
        ("effect_id", schema.EFFECT),
        ("custody_id", schema.CUSTODY),
    ):
        requested = parameters.get(field)
        if (
            requested is not None
            and requested not in rows[table]
            and any(fact.payload.get("subject_id") == requested for fact in events.values())
        ):
            raise AuthorizationCeremonyUnavailable
    expected = {head[field] for field in _ROOTS if head[field] is not None}
    disconnect_id = head["current_disconnect_operation_id"]
    if disconnect_id is not None:
        if disconnect_id not in rows[schema.DISCONNECT]:
            raise AuthorizationCeremonyUnavailable
        disconnect = rows[schema.DISCONNECT][disconnect_id]
        if disconnect["retirement_event_id"] is None and disconnect["proof_event_id"] is None:
            expected.discard(disconnect_id)
            if disconnect_id in operations:
                expected.add(disconnect_id)
    for field, table in (("effect_id", schema.EFFECT),):
        requested = parameters.get(field)
        if requested in rows[table]:
            expected.add(rows[table][requested]["operation_id"])
    current_validation = head["current_validation_digest"]
    if current_validation is not None:
        if current_validation not in rows[schema.VALIDATION]:
            raise AuthorizationCeremonyUnavailable
        expected.add(rows[schema.VALIDATION][current_validation]["operation_id"])
    if not expected.issubset(operations) or len(operations) > _MAX_OPERATIONS:
        raise AuthorizationCeremonyUnavailable
    if set(operations) - expected - {parameters.get("operation_id")}:
        raise AuthorizationCeremonyUnavailable
    expected_custody = {
        row["prior_custody_id"]
        for row in operations.values()
        if row["prior_custody_id"] is not None
    }
    if head["current_custody_id"] is not None:
        expected_custody.add(head["current_custody_id"])
    if not expected_custody.issubset(rows[schema.CUSTODY]):
        raise AuthorizationCeremonyUnavailable
    for table, maximum in _PER_OPERATION.items():
        counts = Counter(
            row["operation_id"] for row in rows[table].values() if row["operation_id"] in operations
        )
        if any(count > maximum for count in counts.values()):
            raise AuthorizationCeremonyUnavailable
    for table, (maximum, kinds) in _PATHS.items():
        for key in rows[table]:
            path = [fact for fact in events.values() if fact.payload.get("subject_id") == key]
            if not 1 <= len(path) <= maximum or any(fact.event_type not in kinds for fact in path):
                raise AuthorizationCeremonyUnavailable
    reservations = {
        fact.payload.get("operation_id")
        for fact in events.values()
        if fact.event_type == OPERATION_RESERVED_EVENT
    }
    if any(
        fact.event_type != REQUESTED and fact.payload.get("operation_id") not in reservations
        for fact in events.values()
    ):
        raise AuthorizationCeremonyUnavailable


def current_query_parts(
    authorization_id=None,
    operation_id=None,
    *,
    connection_id=None,
    profile_id=None,
    effect_id=None,
    custody_id=None,
    binding_digest=None,
    bind,
    dialect="sqlite",
):
    """Closed SQL fragments for the caller's one coherent current-facts query.

    Return CTEs, scalar role/key/position selects, columns, joins and parameters.
    Joins use outer alias ``k``. Canonical payloads are never unioned.
    """
    try:
        if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
            raise AuthorizationCeremonyUnavailable
        parameters = {}
        if binding_digest is not None:
            digest(binding_digest)
            parameters["binding_digest"] = binding_digest
        for field, value in (
            ("operation_id", operation_id),
            ("effect_id", effect_id),
            ("custody_id", custody_id),
        ):
            if value is not None:
                identity(value)
                parameters[field] = value
        target = _target(
            authorization_id, operation_id, connection_id, profile_id, bind, parameters
        )
        return _parts(target, parameters, bind, dialect)
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None


def default_connection_query_parts(*, profile_id, bind, dialect):
    """Cold resource locator; canonical roots are still independently acquired.

    The fixed resource owner supplies ``resource_default_lookup`` in this same
    statement. Its decoder replaces the locator with the exact decoded default
    before calling this module's ordinary canonical validation.
    """
    if type(profile_id) is not str or not 1 <= len(profile_id) <= 256:
        raise AuthorizationCeremonyUnavailable

    def selected(name):
        return (
            "(SELECT connection_id FROM resource_default_lookup)"
            if name == "connection_id"
            else bind(name)
        )

    parameters = {"connection_id": None, "profile_id": profile_id}
    target = (
        f"SELECT authorization_id FROM {schema.HEAD} WHERE connection_id={selected('connection_id')} "
        f"AND authorization_profile_id={selected('profile_id')}"
    )
    ctes, keys, columns, joins, parameters = _parts(target, parameters, selected, dialect)
    return ctes, keys, columns, joins, {"profile_id": profile_id}


def decode_current_records(records, *, event, authorization_id=None, parameters):
    """Decode only this projection's records; no storage access or replay."""
    try:
        records = tuple(records)
        if len(records) > _MAX_ROWS or any(not isinstance(row, Mapping) for row in records):
            raise AuthorizationCeremonyUnavailable
        rows, events, targets, tails, graph_facts = _unpack(records, event)
        _check(rows, events, targets, tails, authorization_id, parameters)
        return rows, events, graph_facts
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None


def load(
    authorization_id=None, operation_id=None, *, read, event, bind, dialect="sqlite", **selectors
):
    """Acquire current facts inside the caller's coherent storage snapshot."""
    part = current_query_parts(
        authorization_id, operation_id, bind=bind, dialect=dialect, **selectors
    )
    if dialect == "oracle":
        from .actor_witnesses import acquire_actor_witnesses

        # Actor selection and the final decoder consume the same exact raw rows.
        # Validate each once within this acquisition; no fact or permission is
        # retained for another read. Include every column, not just the event id,
        # so contradictory duplicate evidence still reaches the normal checks.
        decoded = {}

        def decode_event(row):
            key = tuple(row[name] for name in _EVENT_COLUMNS)
            if key not in decoded:
                if len(decoded) >= _MAX_ROWS:
                    raise AuthorizationCeremonyUnavailable
                decoded[key] = event(row)
            return decoded[key]

        return decode_current_records(
            acquire_actor_witnesses(
                part, read=read, event=decode_event, bind=bind, dialect=dialect
            ),
            event=decode_event,
            authorization_id=authorization_id,
            parameters=part[4],
        )
    if dialect in ("mysql", "sqlserver"):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
            acquire_current,
        )

        return decode_current_records(
            acquire_current(part, read=read, bind=bind, dialect=dialect),
            event=event,
            authorization_id=authorization_id,
            parameters=part[4],
        )
    return decode_current_records(
        _read_part(part, read=read, dialect=dialect),
        event=event,
        authorization_id=authorization_id,
        parameters=part[4],
    )


def _read_part(part, *, read, dialect):
    ctes, keys, columns, joins, parameters = part
    # These graph keys are already the bounded closure. Drive point reads from
    # them rather than letting Oracle hash-join the home's entire graph. Exact
    # row/duplicate validation and the caller's coherent snapshot are unchanged.
    select = (
        "SELECT /*+ LEADING(k) USE_NL(g0 g1 g2 g3) INDEX(g0) INDEX(g1) INDEX(g2) INDEX(g3) */ "
        if dialect == "oracle"
        else "SELECT "
    )
    statement = (
        "WITH "
        + ",\n".join((*ctes, "selected_keys AS (" + " UNION ".join(keys) + ")"))
        + "\n"
        + _bound(
            select + ",".join(columns) + " FROM selected_keys k\n" + "\n".join(joins),
            _MAX_ROWS + 1,
            dialect,
        )
    )
    return read(statement, parameters, _MAX_ROWS + 1)
