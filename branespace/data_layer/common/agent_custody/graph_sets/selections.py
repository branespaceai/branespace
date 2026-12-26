"""Read and update the event-backed client selection graph.

Connection parents travel beside their selection events. Neither long history
nor an unusually large related graph introduces per-record database calls.
The original native replay, graph and adjacency validators still decide validity.
"""

from contextlib import closing
from hashlib import sha256
from importlib import import_module

from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.kernel.domain.extensions.runtime import RuntimeValidationError, require_non_empty
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
    REMOTE_CLIENT_SELECTION_EVENTS,
    REMOTE_CLIENT_SELECTION_RELATION,
    REMOTE_CLIENT_SELECTION_SCHEMA_ID,
    replay_remote_client_selection,
)
from branespace.kernel.ports.extensions.runtime import RuntimeReadError
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionConflict,
    RemoteClientSelectionPersistenceError,
)

from .read import _equal, _rows

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_FIELDS = {
    "lineage": tuple(f"{alias}_{field}" for alias in ("e", "p") for field in _EVENT),
    "brane": ("id", "brane_type", "source_event_id", "created_at"),
    "relation": (
        "id",
        "relation_type",
        "source_event_id",
        "created_at",
        "weight",
        "schema_version",
    ),
    "participant": ("relation_id", "position", "role", "target_type", "target_id"),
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


def _bind(dialect, name):
    return ":" + name if dialect in ("sqlite", "oracle") else f"%({name})s"


def _table(dialect, name):
    return "[__core__].[" + name + "]" if dialect == "sqlserver" else name


def _lineage_query(identity, dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event

        match = "json_extract(e.payload_json,'$.selection_id')=" + _bind(dialect, "cs_identity")
        parent = "json_extract(e.payload_json,'$.record.connection_event_id')"
    else:
        event = import_module(f"branespace.data_layer.{dialect}.substrate.events")._event
        if dialect == "postgresql":
            match = "(e.payload_json::jsonb->>'selection_id') COLLATE \"C\"=" + _bind(
                dialect, "cs_identity"
            )
            parent = "(e.payload_json::jsonb->'record'->>'connection_event_id') COLLATE \"C\""
        else:
            native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
            match = native.identity_match("selection_id", "cs_identity").replace(
                "payload_json", "e.payload_json"
            )
            parent = native.identity_key("record.connection_event_id").replace(
                "payload_json", "e.payload_json"
            )
    fields = [f"{alias}.{field} AS {alias}_{field}" for alias in ("e", "p") for field in _EVENT]
    events = _table(dialect, "events")
    query = (
        f"SELECT {','.join(fields)} FROM {events} e LEFT JOIN {events} p ON p.id={parent} "
        f"WHERE e.event_type IN ({_bind(dialect, 'cs_selected')},{_bind(dialect, 'cs_cleared')}) "
        f"AND ({match})"
    )
    parameters = {
        "cs_identity": identity,
        "cs_selected": REMOTE_CLIENT_SELECTION_EVENTS[0],
        "cs_cleared": REMOTE_CLIENT_SELECTION_EVENTS[1],
    }
    return query, parameters, event


def _selection_query(identity, dialect, *, catalog_parts=None):
    def bind(name):
        return _bind(dialect, name)

    lineage, parameters, event = _lineage_query(identity, dialect)
    participants, relations, branes = (
        _table(dialect, name)
        for name in (
            "relation_participants",
            "relations",
            "branes",
        )
    )
    queries = {
        "lineage": lineage,
        "brane": f"SELECT * FROM {branes} WHERE id={bind('cs_identity')}",
        # A valid expected relation necessarily participates in this complete
        # anchor set. If it does not, the unchanged validator rejects absence.
        "relation": f"SELECT * FROM {relations} WHERE id IN "
        f"(SELECT relation_id FROM {participants} WHERE target_type='brane' "
        f"AND target_id={bind('cs_identity')})",
        "participant": f"SELECT * FROM {participants} WHERE relation_id IN (SELECT id FROM cs_relation)",
    }
    if dialect == "sqlite":
        parameters["cs_relation_kind"] = REMOTE_CLIENT_SELECTION_RELATION
        queries["adjacency"] = (
            "SELECT *,ROW_NUMBER() OVER (ORDER BY relation_id,anchor_target_type,anchor_target_id,"
            "peer_role,peer_target_type,peer_target_id) AS ordinal FROM relation_adjacency "
            f"WHERE relation_id IN (SELECT id FROM cs_relation WHERE relation_type={bind('cs_relation_kind')})"
        )
    fields = _FIELDS
    ctes, owners, columns = [], [], []
    if catalog_parts is not None:
        # The saved-catalog owner adds its one current connection/conflict row.
        # Selection history remains complete and streamed in canonical order.
        prefix, query, catalog_fields, bindings = catalog_parts
        if set(parameters).intersection(bindings):
            raise ValueError
        parameters.update(bindings)
        ctes.append(prefix)
        queries["catalog"] = query
        fields = {**_FIELDS, "catalog": catalog_fields}
    for kind, query in queries.items():
        name, alias = "cs_" + kind, "v_" + kind
        key = (
            "e_id"
            if kind == "lineage"
            else ("relation_id" if kind in ("participant", "adjacency") else "id")
        )
        position = {"lineage": "e_sequence", "participant": "position", "adjacency": "ordinal"}.get(
            kind, "0"
        )
        ctes.append(name + " AS (" + query + ")")
        keys = f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"
        selected = {name + "_" + field: alias + "." + field for field in fields[kind]}
        join = f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
        if position != "0":
            join += f" AND {alias}.{position}=k.record_position"
        owners.append((keys, selected, join))
        columns.extend(selected)
    if dialect == "mysql":
        # Read each component directly. Rejoining the shared lineage CTE
        # produced a server crash in the admitted MySQL 8.4 fixture.
        branches = []
        for kind in queries:
            name = "cs_" + kind
            key = "e_id" if kind == "lineage" else "relation_id" if kind == "participant" else "id"
            position = {"lineage": "v.e_sequence", "participant": "v.position"}.get(kind, "0")
            selected = {name + "_" + field: "v." + field for field in fields[kind]}
            projection = ",".join(
                selected.get(column, "NULL") + " AS " + column for column in columns
            )
            branches.append(
                f"SELECT '{name}' AS record_role,v.{key} AS record_key,"
                f"{position} AS record_position," + projection + " FROM " + name + " v"
            )
        result = "SELECT * FROM (" + " UNION ALL ".join(branches) + ") cs_rows"
    elif dialect in ("oracle", "sqlserver"):
        # Independent owner branches avoid expanding native CLOB join plans.
        branches = []
        for index, (keys, selected, join) in enumerate(owners):
            name = f"cs_keys_{index}"
            ctes.append(name + " AS (" + keys + ")")
            fields = ",".join(selected.get(column, "NULL") + " AS " + column for column in columns)
            branches.append(
                "SELECT k.record_role,k.record_key,k.record_position,"
                + fields
                + " FROM "
                + name
                + " k "
                + join
            )
        result = "SELECT * FROM (" + " UNION ALL ".join(branches) + ") cs_rows"
    else:
        ctes.append("cs_keys AS (" + " UNION ALL ".join(keys for keys, _, _ in owners) + ")")
        result = (
            "SELECT k.record_role,k.record_key,k.record_position,"
            + ",".join(
                expression + " AS " + name
                for _, selected, _ in owners
                for name, expression in selected.items()
            )
            + " FROM cs_keys k "
            + " ".join(join for _, _, join in owners)
        )
    # History is streamed in canonical order, without a row cap or N+1 fallback.
    return (
        "WITH " + ",".join(ctes) + " " + result + " ORDER BY record_role,record_position",
        parameters,
        event,
    )


def replay_selection_rows(store, identity, rows, decode_event):
    current = first = relation_event = None
    for row in rows:
        event = decode_event(row)
        if (event.source, event.actor_id) != (
            REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
            "local.node.operator",
        ):
            raise ValueError
        current = replay_remote_client_selection(
            current,
            event.event_type,
            parse_bounded_json(row["payload_json"], maximum_bytes=65_536),
        )
        if current.payload["selection_id"] != identity:
            raise ValueError
        store._require_connection_event(current, before_sequence=event.sequence)
        if first is None:
            first = event
        if event.event_type == REMOTE_CLIENT_SELECTION_EVENTS[0]:
            relation_event = event.id
    return current, first, relation_event


def require_current_selection_connection(store, value, connection, revision):
    source = value["source_binding"]
    if (
        revision != value["connection_revision"]
        or connection_binding_digest(connection) != value["connection_binding_digest"]
        or connection.connection_type_id != source["connection_type_id"]
        or connection.connection_type_digest != source["connection_type_declaration_digest"]
        or store.connection_event_id(revision) != value["connection_event_id"]
    ):
        raise RemoteClientSelectionConflict("remote_client_selection_connection_stale")


def require_selection_connection_event(value, event, *, before_sequence):
    if (
        event is None
        or event.source != CONNECTION_EVENT_SOURCE
        or not event.sequence < before_sequence
    ):
        raise ValueError
    parser = {
        CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
        CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
    }.get(event.event_type)
    if parser is None:
        raise ValueError
    connection = parser(event.payload)
    source = value["source_binding"]
    if (
        event.sequence != value["connection_revision"]
        or connection["connection_id"] != value["connection_id"]
        or connection["connection_type_id"] != source["connection_type_id"]
        or connection["connection_type_digest"] != source["connection_type_declaration_digest"]
    ):
        raise ValueError


def require_selection_brane(brane, first):
    if brane is None or (brane.brane_type, brane.source_event_id) != (
        REMOTE_CLIENT_SELECTION_SCHEMA_ID,
        first.id,
    ):
        raise RemoteClientSelectionPersistenceError("remote_client_selection_brane_mismatch")


def require_selection_relation(record, event_id, relations, relation):
    if (
        len(relations) != 1
        or relation is None
        or relations[0] != relation
        or (
            relation.relation_type,
            relation.participants,
            relation.source_event_id,
            relation.weight,
            relation.schema_version,
        )
        != (REMOTE_CLIENT_SELECTION_RELATION, record.relation_participants, event_id, 1.0, 1)
    ):
        raise RemoteClientSelectionPersistenceError("remote_client_selection_relation_mismatch")


def require_server_selection_relation(self, record, event_id, *, _graph=None):
    if _graph is None:
        relations = tuple(
            r
            for r in self._relations.list_relations_for_brane(record.payload["selection_id"])
            if r.relation_type == REMOTE_CLIENT_SELECTION_RELATION
        )
        relation = self._relations.get_relation(record.relation_id)
    else:
        related, relation, _ = _graph
        relations = tuple(
            item for item in related if item.relation_type == REMOTE_CLIENT_SELECTION_RELATION
        )
    require_selection_relation(record, event_id, relations, relation)


def _decode_graph(groups, current):
    identity, relation_id = current.payload["selection_id"], current.relation_id
    if len(groups["brane"]) > 1:
        raise ValueError("remote_client_selection_brane_ambiguous")
    members, records = {}, {}
    for row in sorted(groups["participant"], key=lambda row: row["position"]):
        members.setdefault(row["relation_id"], []).append(
            RelationParticipant(
                **{key: value for key, value in row.items() if key != "relation_id"}
            ),
        )
    for row in groups["relation"]:
        records[row["id"]] = Relation(**row, participants=tuple(members.get(row["id"], ())))
    related = tuple(
        sorted(
            (
                record
                for record in records.values()
                if any(
                    member.target_type == "brane" and member.target_id == identity
                    for member in record.participants
                )
            ),
            key=lambda record: (record.created_at, record.id),
        )
    )
    brane = None if not groups["brane"] else Brane(**groups["brane"][0])
    return brane, related, records.get(relation_id)


def read_selection_snapshot(store, identity, *, dialect, implementations):
    if not native_readers_match(
        (store, store._events, store._branes, store._relations), implementations, store._connection
    ):
        return NotImplemented
    query, parameters, event = _selection_query(identity, dialect)
    reader = (
        store._connection.execute(query, parameters)
        if dialect in ("sqlite", "postgresql")
        else import_module(f"branespace.data_layer.{dialect}.database.statements").iter_rows(
            store._connection, query, parameters
        )
    )
    with closing(reader):
        return _decode_selection_rows(store, identity, reader, dialect=dialect, event=event)


def _decode_selection_rows(store, identity, reader, *, dialect, event):
    """Replay the complete ordinary stream; the caller owns its native cursor."""
    groups = {kind: [] for kind in _FIELDS if kind != "lineage"}
    current = first = relation_event = None
    for row in reader:
        kind = row["record_role"].removeprefix("cs_")
        value = {field: row[f"cs_{kind}_{field}"] for field in _FIELDS[kind]}
        if kind != "lineage":
            groups[kind].append(value)
            continue
        item = event({field: value[f"e_{field}"] for field in _EVENT})
        if (item.source, item.actor_id) != (
            REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
            "local.node.operator",
        ):
            raise ValueError("remote_client_selection_source_invalid")
        current = replay_remote_client_selection(
            current,
            item.event_type,
            parse_bounded_json(value["e_payload_json"], maximum_bytes=65_536),
        )
        if current.payload["selection_id"] != identity:
            raise ValueError("remote_client_selection_identity_invalid")
        parent = (
            None
            if value["p_id"] is None
            else event(
                {field: value[f"p_{field}"] for field in _EVENT},
            )
        )
        store._require_connection_event(current, before_sequence=item.sequence, event=parent)
        if first is None:
            first = item
        if item.event_type == REMOTE_CLIENT_SELECTION_EVENTS[0]:
            relation_event = item
    if current is None:
        if groups["brane"]:
            raise RemoteClientSelectionPersistenceError("remote_client_selection_lineage_missing")
        return None
    brane, related, relation = _decode_graph(groups, current)
    store._require_brane(brane, first)
    adjacency = (
        tuple(
            tuple(row[field] for field in _FIELDS["adjacency"])
            for row in groups["adjacency"]
            if row["relation_id"] == current.relation_id
        )
        if dialect == "sqlite"
        else None
    )
    store._require_relation(
        current,
        relation_event.id,
        _graph=(related, relation, relation_event),
        **({"_adjacency": adjacency} if dialect == "sqlite" else {}),
    )
    return current


def _publish_selection(store, expected, replacement, kind, payload):
    """Apply the validated event inside the native selection mutation."""
    identity = replacement.payload["selection_id"]
    if store.get(identity) != expected:
        raise RemoteClientSelectionConflict("remote_client_selection_revision_conflict")
    if replacement.payload["state"] == "selected":
        store._require_current_connection(replacement)
    event = store._events.append(
        event_type=kind,
        source=REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    if expected is None:
        store._branes.create_brane(
            brane_id=identity,
            brane_type=REMOTE_CLIENT_SELECTION_SCHEMA_ID,
            source_event_id=event.id,
        )
    if replacement.payload["state"] == "selected":
        store._write_relation(replacement, event.id)
    if store.get(identity) != replacement:
        raise RemoteClientSelectionPersistenceError("remote_client_selection_readback_unavailable")
    return replacement


def _rebuild_selection(store, selection_id):
    """Restore the projections from native lineage inside the caller's mutation."""
    record, first, relation_event = store._lineage(selection_id)
    if record is None:
        raise RemoteClientSelectionPersistenceError("remote_client_selection_lineage_missing")
    brane = store._branes.get_brane(selection_id)
    if brane is None:
        store._branes.create_brane(
            brane_id=selection_id,
            brane_type=REMOTE_CLIENT_SELECTION_SCHEMA_ID,
            source_event_id=first.id,
        )
    else:
        store._require_brane(brane, first)
    store._write_relation(record, relation_event)
    if store.get(selection_id) != record:
        raise RemoteClientSelectionPersistenceError("remote_client_selection_readback_unavailable")
    return record


def read_selection_from_lineage(store, selection_id):
    """Use the ordinary native readers when a combined snapshot is unavailable."""
    current, first, relation_event = store._lineage(selection_id)
    brane = store._branes.get_brane(selection_id)
    if current is None:
        if brane is not None:
            raise RemoteClientSelectionPersistenceError("remote_client_selection_lineage_missing")
        return None
    store._require_brane(brane, first)
    store._require_relation(current, relation_event)
    return current


def read_agent_jobs(connection, *, job_type, invocation_id, limit, offset, dialect):
    job_type = require_non_empty("job_type", job_type)
    invocation_id = require_non_empty("invocation_id", invocation_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeValidationError("runtime job page limit is invalid.")
    if type(offset) is not int or not 0 <= offset < 2**63:
        raise RuntimeValidationError("runtime job offset is invalid.")
    if len(invocation_id.encode("utf-8")) > 512:
        # Invalid oversized parent metadata keeps the original diagnostic path.
        return NotImplemented
    bind = (lambda key: ":" + key) if dialect in ("sqlite", "oracle") else lambda key: f"%({key})s"
    parameters = dict(invocation_id=invocation_id, page_limit=limit, page_offset=offset)
    if dialect in ("oracle", "mysql", "sqlserver"):
        from hashlib import sha256

        parameters["type_key"] = sha256(job_type.encode("utf-8")).digest()
        kind_match = "j.job_type_key=" + bind("type_key")
    else:
        parameters["job_type"] = job_type
        kind_match = _equal("j.job_type", bind("job_type"), dialect)
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    query = (
        "SELECT j.* FROM (SELECT DISTINCT job_id FROM agent_job_invocations WHERE "
        + _equal("invocation_id", bind("invocation_id"), dialect)
        + " OR invocation_id='?') wanted "
        + join
        + " jobs j ON j.id=wanted.job_id WHERE "
        + kind_match
        + " ORDER BY j.created_at,j.id"
    )
    query += (
        " OFFSET " + bind("page_offset") + " ROWS FETCH NEXT " + bind("page_limit") + " ROWS ONLY"
        if dialect in ("oracle", "sqlserver")
        else " LIMIT " + bind("page_limit") + " OFFSET " + bind("page_offset")
    )
    records = _rows(connection, query, parameters, dialect)
    if any(record["job_type"] != job_type for record in records):
        raise RuntimeReadError("runtime job type index is inconsistent.")
    return records


def job_type_key(job_type):
    return sha256(job_type.encode("utf-8")).digest()
