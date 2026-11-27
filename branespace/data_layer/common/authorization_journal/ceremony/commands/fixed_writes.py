"""Three fixed event sets on the already admitted closed refresh writer.

This is not a generic event or graph port. Native ordering and returned event
identities are verified before the private reducer or projection can be released.
Oracle and SQL Server retain five constituent ordered INSERTs; batching their
driver submission does not make those five facts one database statement.
"""

import json
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    CUSTODY_RESERVED,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
    _coordinates,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    CANDIDATE_VALIDATED,
    POINTER_PUBLISHED,
)
from branespace.kernel.domain.substrate.events import validate_event_payload
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    replay_operation_event,
)

_RESERVATION = (
    OPERATION_RESERVED_EVENT,
    OPERATION_STAGED_EVENT,
    _LIFECYCLE,
    EFFECT_RESERVED_EVENT,
    CUSTODY_RESERVED,
)
_CANDIDATE = (CUSTODY_OBSERVED, CANDIDATE_VALIDATED)
_PUBLICATION = (
    POINTER_PUBLISHED,
    CUSTODY_OBSERVED,
    CUSTODY_OBSERVED,
    OPERATION_SETTLED_EVENT,
    _LIFECYCLE,
)
_EVENT_COLUMNS = ("id", "event_type", "actor_id", "source", "payload_json")
_RETURNED_EVENT_COLUMNS = "sequence,id,event_type,actor_id,source,payload_json,created_at"


def append_reservation(owner, records):
    return _append(owner, records, _RESERVATION)


def append_candidate(owner, records):
    return _append(owner, records, _CANDIDATE)


def append_publication(owner, records):
    return _append(owner, records, _PUBLICATION)


def _append(owner, records, expected_kinds):
    from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
        _Dependencies,
    )
    from branespace.data_layer.common.authorization_journal.phase.closed import closed_phase

    if not closed_phase(owner._observed_phase) or not owner._depth:
        raise AuthorizationCeremonyUnavailable
    owner._require_observed_scope()
    records = tuple(records)
    if tuple(kind for kind, _ in records) != expected_kinds:
        raise AuthorizationCeremonyUnavailable
    authorization_id = records[0][1]["authorization_id"]
    _, entry = owner._entry(authorization_id)
    if entry is None:
        raise AuthorizationCeremonyUnavailable
    before = entry.reducer.state()
    operation = (
        replay_operation_event(None, *records[0]).record
        if expected_kinds == _RESERVATION
        else before.operations[records[0][1]["operation_id"]].record
    )
    if operation.payload["operation_kind"] != "refresh":
        raise AuthorizationCeremonyUnavailable
    owner.require_identity(operation)
    values = []
    for kind, payload in records:
        payload = to_json_compatible(payload)
        validate_event_payload(kind, OPERATION_EVENT_SOURCE, payload)
        if (payload["authorization_id"], payload["operation_id"]) != (
            authorization_id,
            operation.payload["operation_id"],
        ):
            raise AuthorizationCeremonyUnavailable
        owner._require_unused_identity(kind, payload)
        values.append(
            dict(
                id=str(uuid4()),
                event_type=kind,
                actor_id="ai.branespace.core.connections",
                source=OPERATION_EVENT_SOURCE,
                payload_json=json.dumps(
                    payload,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ),
            )
        )
    events = _append_events(owner, tuple(values))
    for event in events:
        state = entry.reducer.state()
        grant = owner._grant(state, event, "refresh")
        entry.reducer.use_dependencies(_Dependencies(state, event, grant))
        entry.reducer.apply(event)
    entry.reducer.finish()
    after = entry.reducer.state()
    if expected_kinds == _RESERVATION:
        _introduce_graph(owner, before, after)
    elif _coordinates(before) != _coordinates(after):
        raise AuthorizationCeremonyUnavailable
    entry.dirty = True
    owner._acknowledge()


def _bindings(owner, columns, values):
    parameters, groups = {}, []
    for index, row in enumerate(values):
        names = tuple(f"r{index}_{column}" for column in columns)
        parameters.update(zip(names, (row[column] for column in columns), strict=True))
        groups.append("(" + ",".join(owner._bind(name) for name in names) + ")")
    return parameters, groups


def _append_events(owner, values):
    count = len(values)
    if count not in (2, 5):
        raise AuthorizationCeremonyUnavailable
    parameters, groups = _bindings(owner, _EVENT_COLUMNS, values)
    prefix = "INSERT INTO events (" + ",".join(_EVENT_COLUMNS) + ") VALUES "
    if owner._dialect in ("sqlite", "postgresql"):
        rows = owner._read(
            prefix + ",".join(groups) + " RETURNING " + _RETURNED_EVENT_COLUMNS,
            parameters,
            count,
        )
    else:
        statement = (
            "SELECT "
            + _RETURNED_EVENT_COLUMNS
            + " FROM events WHERE id IN ("
            + ",".join(owner._bind(f"r{i}_id") for i in range(count))
            + ")"
        )
        identity_parameters = {f"r{i}_id": value["id"] for i, value in enumerate(values)}
        if owner._dialect == "mysql":
            if owner._write(prefix + ",".join(groups), parameters) != count:
                raise AuthorizationCeremonyUnavailable
            rows = owner._read(statement, identity_parameters, count)
        elif owner._dialect == "sqlserver":
            # Its admitted event trigger accepts one ordered fact at a time.
            rows = owner._read(
                "; ".join(prefix + group for group in groups) + "; " + statement,
                parameters,
                count,
            )
        elif owner._dialect == "oracle":
            from branespace.data_layer.oracle.database.statements import execute

            # PL/SQL preserves statement order; INSERT ALL does not define the
            # required order of independently triggered canonical facts. Avoid
            # temporary LOB work for the ordinary bounded refresh payloads.
            large_payloads = tuple(
                f"r{i}_payload_json"
                for i, value in enumerate(values)
                if len(value["payload_json"].encode("utf-8")) > 32767
            )
            execute(
                owner._journal._db,
                "BEGIN " + "; ".join(prefix + group for group in groups) + "; END;",
                parameters,
                clob_parameters=large_payloads,
            )
            rows = owner._read(statement, identity_parameters, count)
        else:
            raise AuthorizationCeremonyUnavailable
    indexed = {row["id"]: row for row in rows}
    if len(rows) != count or len(indexed) != count or set(indexed) != {v["id"] for v in values}:
        raise AuthorizationCeremonyUnavailable
    events = tuple(owner._event(indexed[value["id"]]) for value in values)
    for index, (event, value) in enumerate(zip(events, values, strict=True)):
        if (
            (event.event_type, event.actor_id, event.source)
            != (value["event_type"], value["actor_id"], value["source"])
            or to_json_compatible(event.payload) != json.loads(value["payload_json"])
            or index
            and event.sequence != events[index - 1].sequence + 1
        ):
            raise AuthorizationCeremonyUnavailable
    return events


def _insert_rows(owner, table, columns, values):
    parameters, groups = _bindings(owner, columns, values)
    prefix = "INSERT INTO " + table + " (" + ",".join(columns) + ") "
    if owner._dialect == "oracle":
        # One target statement runs the identity compound trigger once. INSERT
        # ALL re-enters its statement probe while the same target is mutating.
        statement = prefix + " UNION ALL ".join(
            "SELECT " + group[1:-1] + " FROM dual" for group in groups
        )
    elif owner._dialect == "sqlserver":
        # Triggers can suppress native rowcount. Capture each submitted row in
        # the same batch; independently committed graph evidence is still read.
        rows = owner._read(
            "DECLARE @written TABLE (id nvarchar(512)); "
            + prefix
            + "OUTPUT INSERTED."
            + columns[0]
            + " INTO @written VALUES "
            + ",".join(groups)
            + "; SELECT COUNT(*) AS affected FROM @written",
            parameters,
            1,
        )
        if len(rows) != 1 or rows[0]["affected"] != len(values):
            raise AuthorizationCeremonyUnavailable
        return
    else:
        statement = prefix + "VALUES " + ",".join(groups)
    if owner._write(statement, parameters) != len(values):
        raise AuthorizationCeremonyUnavailable


def _introduce_graph(owner, before, after):
    prior_branes, prior_relations = _coordinates(before)
    branes, relations = _coordinates(after)
    for old, new in ((prior_branes, branes), (prior_relations, relations)):
        if any(new.get(key) != value for key, value in old.items()):
            raise AuthorizationCeremonyUnavailable
    branes = {key: value for key, value in branes.items() if key not in prior_branes}
    relations = {key: value for key, value in relations.items() if key not in prior_relations}
    if len(branes) != 3 or len(relations) != 2:
        raise AuthorizationCeremonyUnavailable
    _insert_rows(
        owner,
        "branes",
        ("id", "brane_type", "source_event_id"),
        tuple(
            dict(id=key, brane_type=value.schema, source_event_id=value.event.id)
            for key, value in branes.items()
        ),
    )
    _insert_rows(
        owner,
        "relations",
        ("id", "relation_type", "source_event_id", "weight", "schema_version"),
        tuple(
            dict(
                id=key,
                relation_type=value.schema,
                source_event_id=value.event.id,
                weight=1.0,
                schema_version=1,
            )
            for key, value in relations.items()
        ),
    )
    participants = tuple(
        dict(
            relation_id=key,
            position=p.position,
            role=p.role,
            target_type=p.target_type.value,
            target_id=p.target_id,
        )
        for key, relation in relations.items()
        for p in relation.participants
    )
    if owner._dialect != "sqlite":
        _insert_rows(
            owner,
            "relation_participants",
            ("relation_id", "position", "role", "target_type", "target_id"),
            participants,
        )
        return
    # SQLite stores the derived adjacency; native adapters derive it from the
    # participants. Keep its actual two batches visible to execution accounting.
    connection = owner._journal._db
    cursor = connection.executemany(
        "INSERT INTO relation_participants (relation_id,position,role,target_type,target_id) "
        "VALUES (:relation_id,:position,:role,:target_type,:target_id)",
        participants,
    )
    try:
        if cursor.rowcount != 4:
            raise AuthorizationCeremonyUnavailable
    finally:
        cursor.close()
    adjacency = tuple(
        (
            a.target_type.value,
            a.target_id,
            relation.schema,
            b.role,
            b.target_type.value,
            b.target_id,
            key,
            relation.event.id,
        )
        for key, relation in relations.items()
        for a, b in (relation.participants, relation.participants[::-1])
    )
    cursor = connection.executemany(
        "INSERT INTO relation_adjacency (anchor_target_type,anchor_target_id,relation_type,"
        "source_event_sequence,relation_id,peer_role,peer_target_type,peer_target_id,"
        "relation_created_at,source_event_id) "
        "SELECT ?,?,?,e.sequence,r.id,?,?,?,r.created_at,e.id "
        "FROM relations r JOIN events e ON e.id=r.source_event_id "
        "WHERE r.id=? AND r.source_event_id=?",
        adjacency,
    )
    try:
        if cursor.rowcount != 4:
            raise AuthorizationCeremonyUnavailable
    finally:
        cursor.close()
