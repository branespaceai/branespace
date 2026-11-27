"""Bounded metadata candidates and their complete canonical ownership evidence."""

import json

from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.metadata import require_conversation_metadata
from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def _excluded(components, session, history):
    if history.transition_event_id is not None:
        # Preserve the existing complete restored-tail validation. Its physical
        # cost is reported separately from the initial-history metadata budget.
        return components.exclusions.excluded_conversation_ids(
            session._connection, session.transactions
        )
    sql = components.limit(
        "SELECT * FROM (SELECT 1 AS present FROM core_history_deletion_exclusions "
        "UNION ALL SELECT 1 AS present FROM events WHERE event_type="
        + components.bind("excluded_kind")
        + ") managed_exclusion_presence",
        1,
    )
    if components.read(session._connection, sql, {"excluded_kind": RESTORED_DELETION_EVENT}):
        raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
    return ()


def inspect_metadata(components, session, request, membership):
    if request.kind == "profile":
        return ()
    scope = membership.principal_scope
    excluded = _excluded(components, session, request.expected_history)
    if request.kind == "get" and request.conversation_id in excluded:
        return ()
    sql, values = _candidate_query(components, request, scope, excluded)
    rows = components.read(
        session._connection,
        sql,
        values,
        clobs=("excluded",) if components.dialect == "oracle" else (),
    )
    if len(rows) > (1 if request.kind == "get" else request.limit):
        raise CoreStorageUnavailable("Managed metadata candidates are ambiguous.")
    if not rows:
        return ()
    store = session.conversations
    ownerships = tuple(store._ownership_record(row, scope) for row in rows)
    records = tuple(store._session_record(row) for row in rows)
    wanted = json.dumps(
        [
            {
                "resource_id": value.resource_id,
                "relation_id": value.ownership_relation_id,
                "event_id": value.source_event_id,
            }
            for value in ownerships
        ]
    )
    proof_rows = components.read(
        session._connection,
        _proof_query(components),
        {
            "wanted": wanted,
            "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
        },
        clobs=("wanted",) if components.dialect == "oracle" else (),
    )
    grouped = {value.resource_id: [] for value in ownerships}
    for row in proof_rows:
        if row["n_id"] not in grouped or len(grouped[row["n_id"]]) >= 8:
            raise CoreStorageUnavailable("Managed metadata graph exceeds its bound.")
        grouped[row["n_id"]].append(row)
    event_columns = components.ownership._FACT_COLUMNS["c"]
    for ownership, record in zip(ownerships, records, strict=True):
        evidence = grouped[ownership.resource_id]
        session.ownership._require_ownership_records(ownership, evidence)
        first = evidence[0]
        creation = components.event({name: first["c_" + name] for name in event_columns})
        latest = tuple(
            components.event({name: first[alias + "_" + name] for name in event_columns})
            for alias in ("mt", "ma")
            if first[alias + "_id"] is not None
        )
        require_conversation_metadata(record, creation=creation, latest_field_events=latest)
    return records


def _candidate_query(components, request, scope, excluded):
    dialect, queries, bind = components.dialect, components.queries, components.bind
    values = {
        "principal_id": scope.principal_id,
        "space_id": scope.private_space_id,
        "excluded": json.dumps(tuple(excluded)),
    }
    if dialect == "sqlite":
        sql = queries._PRIVATE_SESSION_SELECT
        ownership = " AND own.principal_id=:principal_id AND own.private_space_id=:space_id"
        ownership += " AND b.id NOT IN (SELECT value FROM json_each(:excluded))"
        unarchived = components.metadata._CANONICAL_UNARCHIVED
    elif dialect == "postgresql":
        sql = queries._PRIVATE_SELECT
        ownership = " AND own.principal_id=%(principal_id)s AND own.private_space_id=%(space_id)s"
        ownership += " AND b.id <> ALL(%(excluded)s)"
        values["excluded"] = list(excluded)
        unarchived = queries._CANONICAL_UNARCHIVED
    else:
        sql, ownership, unarchived = (
            queries.SELECT_PRIVATE_SESSION,
            queries.OWNERSHIP,
            queries.CANONICAL_UNARCHIVED,
        )
    sql += ownership
    if request.kind == "get":
        values["conversation_id"] = request.conversation_id
        return components.limit(sql + " AND b.id=" + bind("conversation_id"), 2), values
    if not request.include_archived:
        sql += unarchived
    collate = {
        "sqlite": "BINARY",
        "postgresql": '"C"',
        "mysql": "utf8mb4_0900_bin",
        "oracle": "BINARY",
        "sqlserver": "Latin1_General_100_BIN2",
    }[dialect]
    sql = "SELECT visible.* FROM (" + sql + ") visible ORDER BY "
    sql += (
        f"visible.updated_at COLLATE {collate} DESC,visible.conversation_id COLLATE {collate} DESC"
    )
    return components.limit(sql, request.limit), values


def _proof_query(components):
    native = components.ownership
    sql = native._BATCH_QUERY
    if sql.count(native._FACT_SELECT) != 1:
        raise CoreStorageUnavailable("Managed ownership query is unavailable.")
    fields, joins = [], []
    for alias, kinds in (
        ("mt", "'kernel.conversation.session.renamed'"),
        ("ma", "'kernel.conversation.session.archived','kernel.conversation.session.restored'"),
    ):
        fields.extend(f"{alias}.{name} AS {alias}_{name}" for name in native._FACT_COLUMNS["c"])
        locator = components.limit(
            "SELECT "
            + ("*" if components.dialect == "oracle" else "id")
            + " FROM events WHERE event_type IN ("
            + kinds
            + ") AND "
            + components.json_equal("payload_json", "session_id", "n.id")
            + " ORDER BY sequence DESC",
            1,
        )
        # Oracle rejects an outer-join column compared with a scalar subquery.
        # Lateral acquisition retains the same exact latest event and <=1 row.
        joins.append(
            f" OUTER APPLY ({locator}) {alias} "
            if components.dialect == "oracle"
            else f" LEFT JOIN events {alias} ON {alias}.id=({locator}) "
        )
    sql = sql.replace(native._FACT_SELECT, native._FACT_SELECT + "," + ",".join(fields), 1)
    head, separator, tail = sql.rpartition("ORDER BY n.id")
    if not separator:
        raise CoreStorageUnavailable("Managed ownership query order is unavailable.")
    return head + "".join(joins) + separator + tail
