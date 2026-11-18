"""Acquire an invocation's canonical lineage and complete receipt in one query.

Bounded relation participants locate the approval and Move. They remain
untrusted until the original decoder compares every participant with the
canonical reservation. No authority decision or database observation is kept.
"""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.transactions.observations import native_readers_match
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    ToolOperationApproval,
    replay_tool_approval_transition,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError

_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_FIELDS = {
    "invocation": ("sequence", "id", "event_type", "payload_json"),
    "approval_event": ("sequence", "id", "payload_json"),
    "approval": ("approval_id", "run_id", "source_model_move_id", "state", "revision",
                 "record_json", "record_digest", "source_event_id"),
    "approval_brane": _BRANE,
    "invocation_brane": _BRANE,
    "relation": ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version"),
    "participant": ("relation_id", "position", "role", "target_type", "target_id"),
    "move": ("id", "run_id", "sequence", "move_type", "state", "payload_json", "created_at", "updated_at"),
}
_MAX_ROWS = 20  # four invocation/approval facts each, seven participants, five point rows


def _approval_match(dialect, parameter):
    if dialect == "sqlite":
        return "json_extract(payload_json, '$.approval_id')=" + parameter
    if dialect == "postgresql":
        return "(payload_json::jsonb ->> 'approval_id')=" + parameter
    placeholder = ":ir_approval" if dialect == "oracle" else "%(ir_approval)s"
    return import_module(f"branespace.data_layer.{dialect}.database.event_queries").identity_match(
        "approval_id", "ir_approval",
    ).replace(placeholder, parameter)


def _parts(invocation_id, dialect, *, lineage_sql):
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else (
        lambda name: f"%({name})s"
    )

    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    def limited(query, maximum):
        if dialect == "sqlserver":
            return query.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        return query + (f" FETCH FIRST {maximum} ROWS ONLY" if dialect == "oracle" else f" LIMIT {maximum}")

    match = _approval_match(dialect, bind("ir_approval"))
    # The native store supplies its original fixed lineage selector, including
    # the exact predicate required by its native identity index. Only its one
    # binding name and selected columns change when nested in this acquisition.
    placeholder = {"sqlite": "?", "postgresql": "%s", "oracle": ":1"}.get(dialect, "%(1)s")
    columns = "SELECT id, event_type, payload_json"
    if not lineage_sql.startswith(columns) or lineage_sql.count(placeholder) != 1:
        raise ValueError("Invocation lineage query is not the fixed native selector.")
    lineage = lineage_sql.replace(columns, "SELECT sequence, id, event_type, payload_json", 1)
    lineage = lineage.replace(placeholder, bind("ir_invocation"))
    parameters = {"ir_invocation": invocation_id, "ir_source": TOOL_APPROVAL_EVENT_SOURCE,
                  "ir_kind": TOOL_APPROVAL_EVENT_TYPE}
    live = " AND EXISTS (SELECT 1 FROM inv_read_invocation)"
    approval_key = "SELECT target_id FROM inv_read_approval_key"
    move_key = "SELECT target_id FROM inv_read_move_key"
    # SQLite column affinity would coerce the JSON expression and prevent its
    # identity-index lookup. Unary + keeps this TEXT value but removes column
    # affinity, preserving the original comparison against a bound string.
    approval_value = "+a.target_id" if dialect == "sqlite" else "a.target_id"
    queries = {
        "invocation": lineage,
        "participant": limited(f"SELECT * FROM {table('relation_participants')} WHERE "
            f"relation_id={bind('ir_invocation')}" + live + " ORDER BY position", 7),
        "approval_event": limited("SELECT sequence,id,payload_json FROM inv_read_approval_key a CROSS JOIN "
            f"{table('events')} WHERE source={bind('ir_source')} AND event_type={bind('ir_kind')} AND ("
            + match.replace(bind("ir_approval"), approval_value) + ") ORDER BY sequence", 4),
        "approval": f"SELECT * FROM {table('agent_tool_operation_approvals')} WHERE approval_id IN ({approval_key})",
        "approval_brane": f"SELECT * FROM {table('branes')} WHERE id IN ({approval_key})",
        "invocation_brane": f"SELECT * FROM {table('branes')} WHERE id={bind('ir_invocation')}" + live,
        # The primary key permits at most one relation. Keep this point read
        # bounded as its own result: merging it into the multi-owner outer join
        # on MySQL can produce a relation key with all-null relation fields.
        "relation": limited(f"SELECT * FROM {table('relations')} WHERE id={bind('ir_invocation')}" + live, 1),
        "move": f"SELECT * FROM {table('moves')} WHERE id IN ({move_key})",
    }
    parts = []
    for kind, query in queries.items():
        name = "inv_read_" + kind
        key = "approval_id" if kind == "approval" else ("relation_id" if kind == "participant" else "id")
        position = "sequence" if kind in ("approval_event", "invocation") else (
            "position" if kind == "participant" else "0"
        )
        alias = "v_" + kind
        ctes = [name + " AS (" + query + ")"]
        if kind == "participant":
            for key_role, role, target in (("approval", "operation_approval", "brane"), ("move", "tool_move", "move")):
                ctes.append(f"inv_read_{key_role}_key AS (SELECT target_id FROM {name} "
                            f"WHERE role='{role}' AND target_type='{target}')")
        parts.append((
            ctes,
            [f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"],
            [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
            [f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
             + (f" AND {alias}.{position}=k.record_position" if position != "0" else "")],
            parameters if not parts else {},
        ))
    return tuple(parts)


def _records(connection, invocation_id, dialect, *, lineage_sql):
    return _acquire_groups(connection, _parts(invocation_id, dialect, lineage_sql=lineage_sql),
                           dialect=dialect, maximum_rows=_MAX_ROWS)


def _acquire_groups(connection, parts, *, dialect, maximum_rows):
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=maximum_rows)
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(sql, parameters)) as cursor:
            records = tuple(dict(row) for row in cursor.fetchmany(maximum_rows + 1))
    else:
        records = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
            connection, sql, parameters,
        )
    if len(records) > maximum_rows:
        raise ToolInvocationPersistenceError("tool_invocation_dependency_overflow")
    groups, seen = {kind: [] for kind in _FIELDS}, set()
    for row in records:
        role, key, position = row["record_role"], row["record_key"], row["record_position"]
        kind = role.removeprefix("inv_read_")
        if kind not in groups or (role, key, position) in seen:
            raise ToolInvocationPersistenceError("tool_invocation_dependency_invalid")
        seen.add((role, key, position))
        groups[kind].append((position, {field: row[f"{role}_{field}"] for field in _FIELDS[kind]}))
    return {kind: tuple(value for _, value in sorted(values, key=lambda item: item[0]))
            for kind, values in groups.items()}


def read_approval_snapshot(store, approval_id, *, dialect, implementations, lineage_sql):
    """The same canonical receipt used by direct approval readers and journals.

    Called inside the approval store's original snapshot. A substituted reader
    keeps its original dispatch; delegated/remembered checks still run below.
    """
    if not native_readers_match((store, store._branes), implementations, store._connection):
        return NotImplemented
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else (
        lambda name: f"%({name})s"
    )
    parameters = {"ar_id": approval_id}
    columns = "SELECT id, payload_json"
    if not lineage_sql.startswith(columns):
        raise ToolApprovalPersistenceError("approval_lineage_selector_invalid")
    lineage = lineage_sql.replace(columns, "SELECT sequence,id,payload_json", 1)
    if dialect == "sqlite":
        if lineage.count("?") != 3:
            raise ToolApprovalPersistenceError("approval_lineage_selector_invalid")
        for name in ("ar_source", "ar_kind", "ar_id"):
            lineage = lineage.replace("?", bind(name), 1)
        parameters.update(ar_source=TOOL_APPROVAL_EVENT_SOURCE, ar_kind=TOOL_APPROVAL_EVENT_TYPE)
    else:
        placeholder = {"postgresql": "%s", "oracle": ":1"}.get(dialect, "%(1)s")
        if lineage.count(placeholder) != 1:
            raise ToolApprovalPersistenceError("approval_lineage_selector_invalid")
        lineage = lineage.replace(placeholder, bind("ar_id"))
    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    queries = {
        "approval_event": lineage,
        "approval": f"SELECT * FROM {table('agent_tool_operation_approvals')} WHERE approval_id={bind('ar_id')}",
        "approval_brane": f"SELECT * FROM {table('branes')} WHERE id={bind('ar_id')}",
    }
    parts = []
    for kind, query in queries.items():
        name, alias = "inv_read_" + kind, "v_" + kind
        key = "approval_id" if kind == "approval" else "id"
        position = "sequence" if kind == "approval_event" else "0"
        parts.append((
            [name + " AS (" + query + ")"],
            [f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"],
            [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
            [f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
             + (f" AND {alias}.{position}=k.record_position" if position != "0" else "")],
            parameters if not parts else {},
        ))
    try:
        groups = _acquire_groups(store._connection, parts, dialect=dialect, maximum_rows=6)
        return _approval(store, approval_id, groups)
    except ToolInvocationPersistenceError:
        raise ToolApprovalPersistenceError("approval_readback_invalid") from None


def _one(groups, kind):
    rows = groups[kind]
    if len(rows) > 1:
        raise ToolInvocationPersistenceError("tool_invocation_dependency_ambiguous")
    return rows[0] if rows else None


def _approval(store, approval_id, groups):
    rows, row = groups["approval_event"], _one(groups, "approval")
    if len(rows) > 3:
        raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
    canonical = None
    for fact in rows:
        canonical = replay_tool_approval_transition(
            canonical, parse_bounded_json(fact["payload_json"], maximum_bytes=32_768),
        )
        if canonical.payload["approval_id"] != approval_id:
            raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
    if canonical is None:
        if row is not None:
            raise ToolApprovalPersistenceError("approval_event_lineage_missing")
        return None
    brane = _one(groups, "approval_brane")
    brane = None if brane is None else Brane(**brane)
    if (brane is None or brane.brane_type != canonical.payload["schema_id"]
            or brane.source_event_id != rows[0]["id"]):
        raise ToolApprovalPersistenceError("approval_brane_mismatch")
    # Allowance and remembered-consent validation stay with their native owners.
    if canonical.delegated:
        store._delegations.require_operation(canonical)
    if canonical.remembered:
        store._remembered.require_operation(canonical)
    if row is None:
        raise ToolApprovalPersistenceError("approval_projection_missing")
    projected = ToolOperationApproval(
        parse_bounded_json(row["record_json"], maximum_bytes=16_384, require_canonical=True),
    )
    if (projected.payload != canonical.payload or row["source_event_id"] != rows[-1]["id"]
            or row["record_digest"] != canonical.digest
            or any(row[key] != canonical.payload[key] for key in (
                "approval_id", "run_id", "source_model_move_id", "state", "revision",
            ))):
        raise ToolApprovalPersistenceError("approval_projection_mismatch")
    return canonical


def _native_readers(store, implementations):
    if not native_readers_match((store, store._approvals), implementations[:2], store._connection):
        return False
    owners = (store, store._approvals, store._approvals._branes,
              store._branes, store._relations, store._runtime,
              store._approvals._delegations, store._approvals._remembered)
    if not native_readers_match(owners, implementations[:8], store._connection):
        return False
    nested = (store._approvals._delegations._events, store._approvals._delegations._branes,
              store._approvals._remembered._events, store._approvals._remembered._branes)
    if not native_readers_match(nested, implementations[8:], store._connection):
        return False
    return store._approvals._transactions is store._transactions


def read_invocation_rows(store, invocation_id, *, dialect, implementations, lineage_sql):
    if not _native_readers(store, implementations):
        return None
    return _records(store._connection, invocation_id, dialect, lineage_sql=lineage_sql)


def read_invocation_dependencies(store, reservation, *, dialect, implementations, groups):
    if groups is None or not _native_readers(store, implementations):
        return None
    if len(groups["participant"]) > 6:
        raise ToolInvocationPersistenceError("tool_invocation_causality_missing")
    # Query locators are projections, not authority. Reject their mismatch
    # before decoding any selected child as this reservation's approval/Move.
    for role, kind, expected in (
        ("operation_approval", "brane", reservation.approval.payload["approval_id"]),
        ("tool_move", "move", reservation.payload["move_id"]),
    ):
        targets = tuple(row["target_id"] for row in groups["participant"]
                        if row["role"] == role and row["target_type"] == kind)
        if targets != (expected,):
            raise ToolInvocationPersistenceError("tool_invocation_causality_missing")
    brane, relation, move = (_one(groups, kind) for kind in ("invocation_brane", "relation", "move"))
    if relation is not None:
        relation = Relation(**relation, participants=tuple(
            RelationParticipant(**{key: value for key, value in row.items() if key != "relation_id"})
            for row in groups["participant"]
        ))
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.runtime.store import move_from_row
    else:
        move_from_row = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")._move
    return (
        None if brane is None else Brane(**brane), relation,
        _approval(store._approvals, reservation.approval.payload["approval_id"], groups),
        None if move is None else move_from_row(move),
    )
