"""Complete invocation receipts as one bounded set in the caller's snapshot.

Each selector retains the scalar reader's overflow windows and native decoder.
Only keys are unioned; native JSON/LOB payload columns stay in typed joins.
"""

import re
from sys import modules

from branespace.data_layer.common.agent_custody.graph_sets.read import _rows
from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
    _FIELDS,
    _MAX_ROWS,
    _acquire_rows,
    _approval,
    _approval_match,
    _approval_parts,
    _groups,
    _native_readers,
    _parts,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_TOOL_CALLS,
    require_correlation_id,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError


def require_unused_reservation(store, reservation, *, dialect, implementations):
    """Read the new invocation's absence and its canonical approval at one cut."""
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    approval = reservation.approval
    identity, approval_id = reservation.payload["invocation_id"], approval.payload["approval_id"]
    grouped = None
    if (
        type(phase) is _ClosedCommandPhase
        and phase._native_invocation_command
        and phase._invocation_store is store
        and not approval.delegated
        and not approval.remembered
        and _native_readers(store, implementations)
    ):
        phase.require_scope(phase.scope)
        lineage = _parts(identity, dialect, lineage_sql=store._lineage_sql())[0]
        # Only the indexed invocation window participates, without its other
        # readers' parameters. In particular Oracle binds every supplied name.
        lineage = (*lineage[:4], {"ir_invocation": identity})
        approval_sql = modules[type(store._approvals).__module__]._APPROVAL_LINEAGE_SQL
        parts = (lineage, *_approval_parts(approval_id, dialect, approval_sql))
        rows = _acquire_rows(store._connection, parts, dialect=dialect, maximum_rows=10)
        if not any(row["record_role"] == "inv_read_invocation" for row in rows):
            grouped = _groups(rows, 10)
    # An existing or malformed prefix still goes through its full decoder.
    if grouped is None and store._read(identity) is not None:
        raise ToolInvocationPersistenceError("tool_invocation_identity_reused")
    current = (
        store._approvals.get_by_id(approval_id)
        if grouped is None
        else _approval(store._approvals, approval_id, grouped)
    )
    if current != approval:
        raise ToolInvocationPersistenceError("tool_approval_compare_and_set_lost")


def transition_prefix(store, expected, *, settling, dialect, implementations):
    """Read the exact receipt and its live parents together before dispatch or settlement."""
    from branespace.data_layer.common.agent_custody.turns.graph import _Native
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
    from branespace.kernel.ports.tools.invocations import ToolInvocationRecord

    state = "completed" if settling else "running"
    phase = getattr(store._transactions, "_storage_phase", None)
    rows = None
    if (
        type(expected) is ToolInvocationRecord
        and type(phase) is _ClosedCommandPhase
        and phase._invocation_store is store
        and phase._native_invocation_command
        and _native_readers(store, implementations)
        and not expected.reservation.approval.delegated
        and not expected.reservation.approval.remembered
    ):
        phase.require_scope(phase.scope)
        value, approval = expected.reservation.payload, expected.reservation.approval.payload
        native = _Native(dialect)
        table, bind = native.table, native.bind
        parents = (
            [
                f"ir_live_parent AS (SELECT m.id, source.move_type FROM {table('moves')} m "
                f"JOIN {table('runs')} r ON r.id=m.run_id JOIN {table('jobs')} j ON j.id=r.job_id "
                f"JOIN {table('moves')} source ON source.run_id=r.id "
                f"WHERE m.id={bind('ir_move')} AND r.id={bind('ir_run')} AND j.id={bind('ir_job')} "
                f"AND source.id={bind('ir_model')} AND m.state={bind('ir_state')} "
                "AND r.state='running' AND j.state='running' AND source.state='completed')"
            ],
            [
                "SELECT 'ir_live_parent' AS record_role,id AS record_key,0 AS record_position FROM ir_live_parent"
            ],
            ["ilp.move_type AS ir_model_type"],
            [
                "LEFT JOIN ir_live_parent ilp ON k.record_role='ir_live_parent' AND ilp.id=k.record_key"
            ],
            dict(
                ir_move=value["move_id"],
                ir_run=approval["run_id"],
                ir_job=approval["job_id"],
                ir_model=approval["source_model_move_id"],
                ir_state=state,
            ),
        )
        parts = _parts(value["invocation_id"], dialect, lineage_sql=store._lineage_sql())
        rows = _acquire_rows(
            store._connection, (*parts, parents), dialect=dialect, maximum_rows=_MAX_ROWS + 1
        )
        live = [row["ir_model_type"] for row in rows if row["record_role"] == "ir_live_parent"]
        groups = _groups([row for row in rows if row["record_role"] != "ir_live_parent"], _MAX_ROWS)
        current = store._require_current(expected, check_move_state=not settling, _acquired=groups)
    else:
        current = (
            store._require_current(expected, check_move_state=False)
            if settling
            else store._require_current(expected)
        )
    if settling and current.settlement is not None:
        raise ToolInvocationPersistenceError("tool_settlement_already_recorded")
    if not settling and current.revision != 1:
        raise ToolInvocationPersistenceError("tool_dispatch_already_consumed")
    if rows is None:
        if settling:
            store._require_live(current.reservation, move_state=state)
        else:
            store._require_live(current.reservation)
    elif live != ["agent.run.model_inference.v1"]:
        raise ToolInvocationPersistenceError("tool_invocation_parent_not_live")
    return current


def final_invocation_record(store, identity, *, dialect, implementations):
    """Verify the canonical record with its enclosing writer's final admission facts."""
    from branespace.data_layer.common.transactions.admission import writer_receipt_records
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
    from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is _ClosedCommandPhase
        and phase.parent is not None
        and phase._native_invocation_command
        and phase._invocation_store is store
        and _native_readers(store, implementations)
    ):
        parts = _parts(identity, dialect, lineage_sql=store._lineage_sql())
        parts_owner = getattr(phase.session, "_fact_components", None) or installed_fact_components(
            dialect
        )
        rows = writer_receipt_records(phase, parts_owner, parts, _MAX_ROWS)
        if rows is not NotImplemented:
            return store._read(identity, _acquired=_groups(rows, _MAX_ROWS))
    return store._read(identity)


def read_invocation_history(store, rows, *, dialect, implementations):
    """Validate a Run's ordered history in the snapshot that selected its IDs."""
    identities = tuple(row["invocation_id"] for row in rows)
    if len(identities) <= 1:
        return tuple(store._read(identity) for identity in identities)
    try:
        for identity in identities:
            require_correlation_id(identity)
    except ValueError:
        # Preserve the scalar reader's first error on malformed stored coordinates.
        return tuple(store._read(identity) for identity in identities)
    records = []
    for offset in range(0, len(identities), MAX_TOOL_CALLS):
        records.extend(
            read_invocations(
                store,
                identities[offset : offset + MAX_TOOL_CALLS],
                dialect=dialect,
                implementations=implementations,
                fallback=store._read,
            )
        )
    return tuple(records)


def read_invocations(store, identities, *, dialect, implementations, fallback):
    if type(identities) is not tuple or len(identities) > MAX_TOOL_CALLS:
        raise ToolInvocationPersistenceError("tool_invocation_set_invalid")
    for identity in identities:
        require_correlation_id(identity)
    if not identities:
        return ()
    if not _native_readers(store, implementations):
        return tuple(fallback(identity) for identity in identities)
    # Preserve positions and separate returned DTOs even for repeated selectors.
    unique = tuple(dict.fromkeys(identities))
    sql, values = _query(unique, dialect, store._lineage_sql())
    rows = _rows(store._connection, sql, values, dialect)
    groups = _group(rows, len(unique))
    indexed = dict(zip(unique, groups, strict=True))
    return tuple(store._read(identity, _acquired=indexed[identity]) for identity in identities)


def _query(identities, dialect, lineage_sql):
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    table = (
        (lambda name: "[__core__].[" + name + "]") if dialect == "sqlserver" else lambda name: name
    )
    values = {f"is_id_{index}": value for index, value in enumerate(identities)}
    wanted = " UNION ALL ".join(
        f"SELECT {index} AS record_owner,{bind(f'is_id_{index}')} AS invocation_id"
        + (" FROM dual" if dialect == "oracle" else "")
        for index in range(len(identities))
    )
    prefix = "SELECT id, event_type, payload_json FROM events WHERE"
    placeholder = {"sqlite": "?", "postgresql": "%s", "oracle": ":1"}.get(dialect, "%(1)s")
    if (
        not lineage_sql.startswith(prefix)
        or lineage_sql.count(placeholder) != 1
        or "ORDER BY" not in lineage_sql
    ):
        raise ToolInvocationPersistenceError("tool_invocation_selector_invalid")
    predicate = lineage_sql[len(prefix) :].rsplit("ORDER BY", 1)[0].strip()
    selector = "+w.invocation_id" if dialect == "sqlite" else "w.invocation_id"
    predicate = predicate.replace(placeholder, selector)
    predicate = re.sub(r"\b(payload_json|source|event_type)\b", r"e.\1", predicate)
    ctes = ["inv_set_wanted AS (" + wanted + ")"]

    def window(name, query, order, maximum):
        ctes.append(
            f"inv_set_{name} AS (SELECT * FROM (SELECT {query},ROW_NUMBER() OVER "
            f"(PARTITION BY w.record_owner ORDER BY {order}) AS row_ordinal "
            + windows[name]
            + f") inv_set_{name}_rows WHERE row_ordinal<={maximum})"
        )

    live = "EXISTS (SELECT 1 FROM inv_set_invocation i WHERE i.record_owner=w.record_owner)"
    windows = {
        "invocation": f"FROM inv_set_wanted w CROSS JOIN {table('events')} e WHERE " + predicate,
        "participant": f"FROM inv_set_wanted w JOIN {table('relation_participants')} p "
        "ON p.relation_id=w.invocation_id WHERE " + live,
    }
    window(
        "invocation", "w.record_owner,e.sequence,e.id,e.event_type,e.payload_json", "e.sequence", 4
    )
    window(
        "participant",
        "w.record_owner,p.relation_id,p.position,p.role,p.target_type,p.target_id",
        "p.position",
        7,
    )
    for kind, role, target in (
        ("approval", "operation_approval", "brane"),
        ("move", "tool_move", "move"),
    ):
        ctes.append(
            f"inv_set_{kind}_key AS (SELECT DISTINCT record_owner,target_id FROM inv_set_participant "
            f"WHERE role='{role}' AND target_type='{target}')"
        )
    values.update(is_source=TOOL_APPROVAL_EVENT_SOURCE, is_kind=TOOL_APPROVAL_EVENT_TYPE)
    approval_selector = "+a.target_id" if dialect == "sqlite" else "a.target_id"
    approval_predicate = _approval_match(dialect, approval_selector).replace(
        "payload_json", "e.payload_json"
    )
    ctes.append(
        "inv_set_approval_event AS (SELECT * FROM (SELECT a.record_owner,e.sequence,e.id,e.payload_json,"
        "ROW_NUMBER() OVER (PARTITION BY a.record_owner ORDER BY e.sequence) AS row_ordinal "
        f"FROM inv_set_approval_key a CROSS JOIN {table('events')} e "
        f"WHERE e.source={bind('is_source')} AND e.event_type={bind('is_kind')} AND "
        + approval_predicate
        + ") inv_set_approval_event_rows WHERE row_ordinal<=4)"
    )
    for kind, source, key, locator in (
        ("approval", "agent_tool_operation_approvals", "approval_id", "approval"),
        ("approval_brane", "branes", "id", "approval"),
        ("move", "moves", "id", "move"),
    ):
        ctes.append(
            f"inv_set_{kind} AS (SELECT a.record_owner,v.* FROM inv_set_{locator}_key a "
            f"JOIN {table(source)} v ON v.{key}=a.target_id)"
        )
    for kind, source in (("invocation_brane", "branes"), ("relation", "relations")):
        query = (
            f"SELECT w.record_owner,v.* FROM inv_set_wanted w "
            f"JOIN {table(source)} v ON v.id=w.invocation_id WHERE {live}"
        )
        if kind == "relation":
            # As in the scalar receipt, retain a materialized point-row owner
            # on MySQL instead of merging it into the heterogeneous outer join.
            if dialect == "sqlserver":
                query = query.replace("SELECT ", f"SELECT TOP ({len(identities)}) ", 1)
            else:
                query += (
                    f" FETCH FIRST {len(identities)} ROWS ONLY"
                    if dialect == "oracle"
                    else f" LIMIT {len(identities)}"
                )
        ctes.append(f"inv_set_{kind} AS ({query})")
    keys, fields, joins = [], [], []
    for kind, names in _FIELDS.items():
        name, alias = "inv_set_" + kind, "v_" + kind
        key = (
            "approval_id"
            if kind == "approval"
            else "relation_id"
            if kind == "participant"
            else "id"
        )
        position = (
            "sequence"
            if kind in ("invocation", "approval_event")
            else "position"
            if kind == "participant"
            else "0"
        )
        keys.append(
            f"SELECT record_owner,'inv_read_{kind}' AS record_role,{key} AS record_key,"
            f"{position} AS record_position FROM {name}"
        )
        fields.extend(f"{alias}.{field} AS inv_read_{kind}_{field}" for field in names)
        joins.append(
            f"LEFT JOIN {name} {alias} ON k.record_owner={alias}.record_owner "
            f"AND k.record_role='inv_read_{kind}' AND k.record_key={alias}.{key}"
            + (f" AND k.record_position={alias}.{position}" if position != "0" else "")
        )
    ctes.append("inv_set_keys AS (" + " UNION ALL ".join(keys) + ")")
    maximum = _MAX_ROWS * len(identities) + 1
    sql = (
        "WITH "
        + ",".join(ctes)
        + " SELECT "
        + (f"TOP ({maximum}) " if dialect == "sqlserver" else "")
    )
    sql += "k.record_owner,k.record_role,k.record_key,k.record_position," + ",".join(fields)
    sql += " FROM inv_set_keys k " + " ".join(joins)
    if dialect != "sqlserver":
        sql += f" FETCH FIRST {maximum} ROWS ONLY" if dialect == "oracle" else f" LIMIT {maximum}"
    return sql, values


def _group(records, count):
    if len(records) > _MAX_ROWS * count:
        raise ToolInvocationPersistenceError("tool_invocation_dependency_overflow")
    result = [{kind: [] for kind in _FIELDS} for _ in range(count)]
    seen, totals = set(), [0] * count
    for row in records:
        owner, role, key, position = (
            row[name] for name in ("record_owner", "record_role", "record_key", "record_position")
        )
        kind = role.removeprefix("inv_read_")
        if (
            type(owner) is not int
            or not 0 <= owner < count
            or kind not in _FIELDS
            or (owner, role, key, position) in seen
        ):
            raise ToolInvocationPersistenceError("tool_invocation_dependency_invalid")
        seen.add((owner, role, key, position))
        totals[owner] += 1
        if totals[owner] > _MAX_ROWS:
            raise ToolInvocationPersistenceError("tool_invocation_dependency_overflow")
        result[owner][kind].append(
            (position, {field: row[f"{role}_{field}"] for field in _FIELDS[kind]})
        )
    return tuple(
        {
            kind: tuple(value for _, value in sorted(values, key=lambda item: item[0]))
            for kind, values in groups.items()
        }
        for groups in result
    )
