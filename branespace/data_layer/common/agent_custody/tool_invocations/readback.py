"""Acquire an invocation's canonical lineage and complete receipt in one query.

Bounded relation participants locate the approval and Move. They remain
untrusted until the original decoder compares every participant with the
canonical reservation. No authority decision or database observation is kept.
"""

from contextlib import closing
from dataclasses import dataclass
from importlib import import_module
from sys import modules

from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.data_layer.common.transactions.query_parts import statement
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
    "approval": (
        "approval_id",
        "run_id",
        "source_model_move_id",
        "state",
        "revision",
        "record_json",
        "record_digest",
        "source_event_id",
    ),
    "approval_brane": _BRANE,
    "invocation_brane": _BRANE,
    "relation": (
        "id",
        "relation_type",
        "source_event_id",
        "created_at",
        "weight",
        "schema_version",
    ),
    "participant": ("relation_id", "position", "role", "target_type", "target_id"),
    "move": (
        "id",
        "run_id",
        "sequence",
        "move_type",
        "state",
        "payload_json",
        "created_at",
        "updated_at",
    ),
}
_MAX_ROWS = 20  # four invocation/approval facts each, seven participants, five point rows


def _approval_match(dialect, parameter):
    if dialect == "sqlite":
        return "json_extract(payload_json, '$.approval_id')=" + parameter
    if dialect == "postgresql":
        return "(payload_json::jsonb ->> 'approval_id')=" + parameter
    placeholder = ":ir_approval" if dialect == "oracle" else "%(ir_approval)s"
    return (
        import_module(f"branespace.data_layer.{dialect}.database.event_queries")
        .identity_match(
            "approval_id",
            "ir_approval",
        )
        .replace(placeholder, parameter)
    )


def _parts(invocation_id, dialect, *, lineage_sql):
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: f"%({name})s")
    )

    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    def limited(query, maximum):
        if dialect == "sqlserver":
            return query.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        return query + (
            f" FETCH FIRST {maximum} ROWS ONLY" if dialect == "oracle" else f" LIMIT {maximum}"
        )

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
    parameters = {
        "ir_invocation": invocation_id,
        "ir_source": TOOL_APPROVAL_EVENT_SOURCE,
        "ir_kind": TOOL_APPROVAL_EVENT_TYPE,
    }
    live = " AND EXISTS (SELECT 1 FROM inv_read_invocation)"
    approval_key = "SELECT target_id FROM inv_read_approval_key"
    move_key = "SELECT target_id FROM inv_read_move_key"
    # SQLite column affinity would coerce the JSON expression and prevent its
    # identity-index lookup. Unary + keeps this TEXT value but removes column
    # affinity, preserving the original comparison against a bound string.
    approval_value = "+a.target_id" if dialect == "sqlite" else "a.target_id"
    queries = {
        "invocation": lineage,
        "participant": limited(
            f"SELECT * FROM {table('relation_participants')} WHERE "
            f"relation_id={bind('ir_invocation')}" + live + " ORDER BY position",
            7,
        ),
        "approval_event": limited(
            "SELECT sequence,id,payload_json FROM inv_read_approval_key a CROSS JOIN "
            f"{table('events')} WHERE source={bind('ir_source')} AND event_type={bind('ir_kind')} AND ("
            + match.replace(bind("ir_approval"), approval_value)
            + ") ORDER BY sequence",
            4,
        ),
        "approval": f"SELECT * FROM {table('agent_tool_operation_approvals')} WHERE approval_id IN ({approval_key})",
        "approval_brane": f"SELECT * FROM {table('branes')} WHERE id IN ({approval_key})",
        "invocation_brane": f"SELECT * FROM {table('branes')} WHERE id={bind('ir_invocation')}"
        + live,
        # The primary key permits at most one relation. Keep this point read
        # bounded as its own result: merging it into the multi-owner outer join
        # on MySQL can produce a relation key with all-null relation fields.
        "relation": limited(
            f"SELECT * FROM {table('relations')} WHERE id={bind('ir_invocation')}" + live, 1
        ),
        "move": f"SELECT * FROM {table('moves')} WHERE id IN ({move_key})",
    }
    parts = []
    for kind, query in queries.items():
        name = "inv_read_" + kind
        key = (
            "approval_id"
            if kind == "approval"
            else ("relation_id" if kind == "participant" else "id")
        )
        position = (
            "sequence"
            if kind in ("approval_event", "invocation")
            else ("position" if kind == "participant" else "0")
        )
        alias = "v_" + kind
        ctes = [name + " AS (" + query + ")"]
        if kind == "participant":
            for key_role, role, target in (
                ("approval", "operation_approval", "brane"),
                ("move", "tool_move", "move"),
            ):
                ctes.append(
                    f"inv_read_{key_role}_key AS (SELECT target_id FROM {name} "
                    f"WHERE role='{role}' AND target_type='{target}')"
                )
        parts.append(
            (
                ctes,
                [
                    f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"
                ],
                [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
                [
                    f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
                    + (f" AND {alias}.{position}=k.record_position" if position != "0" else "")
                ],
                parameters if not parts else {},
            )
        )
    return tuple(parts)


def _records(connection, invocation_id, dialect, *, lineage_sql):
    return _acquire_groups(
        connection,
        _parts(invocation_id, dialect, lineage_sql=lineage_sql),
        dialect=dialect,
        maximum_rows=_MAX_ROWS,
    )


@dataclass(frozen=True, slots=True)
class ReadbackSelection:
    invocation_id: str | None
    lineage_sql: str
    grants: tuple
    catalog: tuple | None
    connections: object
    approval_id: str | None = None


@dataclass(frozen=True, slots=True)
class ReadbackEvidence:
    selection: ReadbackSelection
    records: tuple
    grants: tuple
    binding_rows: tuple


def tool_readback_selectors(invocation_id, grants, catalog, approval_id):
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
    from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

    if (approval_id is None) == (invocation_id is None):
        raise ValueError("Select exactly one tool receipt.")
    require_correlation_id(approval_id if invocation_id is None else invocation_id)
    if (
        type(grants) is not tuple
        or len(grants) > 6
        or any(type(g) is not ScopedPermissionGrant for g in grants)
        or len(set(grants)) != len(grants)
    ):
        raise ValueError("Invalid tool readback grant selectors.")
    if catalog is not None and (
        type(catalog) is not tuple
        or len(catalog) != 2
        or any(type(key) is not str or not 0 < len(key.encode()) <= 4096 for key in catalog)
    ):
        raise ValueError("Invalid tool catalog selectors.")
    return invocation_id, grants, catalog, approval_id


def selected_readback(session, invocation_id, grants, catalog, approval_id=None):
    """The readback writer can acquire this exact invocation as it opens."""
    from branespace.data_layer.common.transactions.fact_readers import (
        fixed_fact_program,
        installed_fact_components,
    )
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded

    store = session.tool_invocations
    native = modules.get(type(store).__module__)
    readers = getattr(native, "_READBACK_READERS", None)
    if (
        not readers
        or store._connection is not session._connection
        or store._transactions is not session.transactions
        or not fixed_writer_reads_excluded(session)
        or not _native_readers(store, readers)
    ):
        return None
    components = installed_fact_components(type(store).__module__.split(".")[2])
    if (
        type(session.scoped_permissions) is not components.pair_readers[1]
        or session.scoped_permissions._transactions is not session.transactions
        or session.scoped_permissions._connection is not session._connection
        or not fixed_fact_program(components)
    ):
        grants = ()
    connections = modules.get(type(session.connections).__module__)
    if catalog is not None and getattr(connections, "_LATEST_EVENT", None) is None:
        catalog = None
    lineage = (
        store._lineage_sql()
        if approval_id is None
        else modules[type(store._approvals).__module__]._APPROVAL_LINEAGE_SQL
    )
    return ReadbackSelection(invocation_id, lineage, grants, catalog, connections, approval_id)


def readback_parts(dialect, selected):
    from branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings import (
        readback_binding_part,
    )
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
    from branespace.data_layer.common.transactions.fact_readers.grants import grant_parts

    if selected.approval_id is None:
        receipt = _parts(selected.invocation_id, dialect, lineage_sql=selected.lineage_sql)
    else:
        receipt = _approval_parts(selected.approval_id, dialect, selected.lineage_sql)
    parts = (
        *receipt,
        *grant_parts(installed_fact_components(dialect), selected.grants, protected=True),
    )
    if selected.catalog is not None:
        parts += (readback_binding_part(dialect, selected.catalog, selected.connections),)
    return parts


def readback_groups(records, selection):
    # Discard all other participants' columns before retaining these rows. Parsing
    # and rejection belong to the actual reader, after its authority checks.
    from branespace.data_layer.common.transactions.fact_readers.grants import selected_grant_rows

    selected = []
    for row in records:
        role = row["record_role"]
        if role.startswith("inv_read_"):
            selected.append(
                {
                    field: row[field]
                    for field in (
                        "record_role",
                        "record_key",
                        "record_position",
                        *(role + "_" + name for name in _FIELDS[role.removeprefix("inv_read_")]),
                    )
                }
            )
    grant_rows = tuple(
        selected_grant_rows(records, index) for index in range(len(selection.grants))
    )
    bindings = tuple(
        {
            key.removeprefix("visit_binding_"): row[key]
            for key in tuple(row.keys())
            if key.startswith("visit_binding_")
        }
        for row in records
        if row["record_role"] == "visit_saved_binding"
    )
    return ReadbackEvidence(selection, tuple(selected), grant_rows, bindings)


def _entry_readback(store):
    from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is None
        or phase.observation.tool_readback is None
        or phase._entry_visit is not phase.observation
        or store._connection is not phase.session._connection
        or initial_writer_admission(phase) is None
    ):
        return None
    return phase.observation.tool_readback


def _phase_records(store):
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is StorageObservationPhase
        and store._connection is phase.session._connection
        and store._transactions is phase.session.transactions
    ):
        return phase_record_observations(phase)
    return None


def entry_grants(store, grants, components, scope):
    """Supply only a requested grant's own protected head and projection at this cut."""
    from branespace.data_layer.common.transactions.fact_readers.grants import decode_grant

    evidence = _entry_readback(store)
    if evidence is None or not evidence.selection.grants:
        return NotImplemented
    phase = store._transactions._storage_phase
    if (
        phase.session.scoped_permissions is not store
        or getattr(phase.session, "_fact_components", components) is not components
        or not all(grant in evidence.selection.grants for grant in grants)
    ):
        return NotImplemented
    return tuple(
        decode_grant(
            evidence.grants[evidence.selection.grants.index(grant)], grant, components, scope=scope
        )
        for grant in grants
    )


def entry_catalog_binding(store, coordinate, fields):
    evidence = _entry_readback(store)
    if evidence is None or evidence.selection.catalog != coordinate:
        return NotImplemented
    session = store._transactions._storage_phase.session
    if (
        session.catalog_operations is not store
        or modules.get(type(session.connections).__module__) is not evidence.selection.connections
        or any(set(row) != set(fields) for row in evidence.binding_rows)
    ):
        return NotImplemented
    return evidence.binding_rows


def _acquire_rows(connection, parts, *, dialect, maximum_rows):
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=maximum_rows)
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(sql, parameters)) as cursor:
            records = tuple(dict(row) for row in cursor.fetchmany(maximum_rows + 1))
    else:
        records = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
            connection,
            sql,
            parameters,
        )
    return records


def _acquire_groups(connection, parts, *, dialect, maximum_rows):
    rows = _acquire_rows(connection, parts, dialect=dialect, maximum_rows=maximum_rows)
    return _groups(rows, maximum_rows)


def _groups(records, maximum_rows):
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
    return {
        kind: tuple(value for _, value in sorted(values, key=lambda item: item[0]))
        for kind, values in groups.items()
    }


def read_approval_snapshot(store, approval_id, *, dialect, implementations, lineage_sql):
    """The same canonical receipt used by direct approval readers and journals.

    Called inside the approval store's original snapshot. A substituted reader
    keeps its original dispatch; delegated/remembered checks still run below.
    """
    if not native_readers_match((store, store._branes), implementations, store._connection):
        return NotImplemented
    selected = _entry_readback(store)
    observed = _phase_records(store)
    if observed is not None:
        shared = observed.retained(("tool_approvals", ("readback_groups", approval_id, dialect)))
        if shared is not NotImplemented:
            return _approval(store, approval_id, shared)
    if selected is not None:
        records = selected.records
        targets = tuple(
            row["inv_read_participant_target_id"]
            for row in records
            if row["record_role"] == "inv_read_participant"
            and row["inv_read_participant_role"] == "operation_approval"
            and row["inv_read_participant_target_type"] == "brane"
        )
        if targets == (approval_id,) or selected.selection.approval_id == approval_id:
            relevant = tuple(
                row
                for row in records
                if row["record_role"]
                in ("inv_read_approval", "inv_read_approval_event", "inv_read_approval_brane")
            )
            try:
                return _approval(store, approval_id, _groups(relevant, 6))
            except ToolInvocationPersistenceError:
                raise ToolApprovalPersistenceError("approval_readback_invalid") from None
    try:
        parts = _approval_parts(approval_id, dialect, lineage_sql)
        groups = _acquire_groups(store._connection, parts, dialect=dialect, maximum_rows=6)
        return _approval(store, approval_id, groups)
    except ToolInvocationPersistenceError:
        raise ToolApprovalPersistenceError("approval_readback_invalid") from None


def final_approval_snapshot(store, expected, *, dialect, implementations, lineage_sql):
    """Join the final canonical approval read to its writer's exit observation."""
    from branespace.data_layer.common.transactions.admission import writer_receipt_records
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    identity = expected.payload["approval_id"]
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is StorageObservationPhase
        and phase.scope is not None
        and phase.session.tool_approvals is store
        and phase.session._connection is store._connection
        and not expected.remembered
        and not expected.delegated
        and native_readers_match((store, store._branes), implementations, store._connection)
    ):
        with store._read_boundary():
            parts = _approval_parts(identity, dialect, lineage_sql)
            parts_owner = getattr(
                phase.session, "_fact_components", None
            ) or installed_fact_components(dialect)
            rows = writer_receipt_records(phase, parts_owner, parts, 6)
            if rows is not NotImplemented:
                try:
                    return _approval(store, identity, _groups(rows, 6))
                except ToolInvocationPersistenceError:
                    raise ToolApprovalPersistenceError("approval_readback_invalid") from None
    return store.get_by_id(identity)


def _approval_parts(approval_id, dialect, lineage_sql):
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: f"%({name})s")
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
        parts.append(
            (
                [name + " AS (" + query + ")"],
                [
                    f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"
                ],
                [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
                [
                    f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
                    + (f" AND {alias}.{position}=k.record_position" if position != "0" else "")
                ],
                parameters if not parts else {},
            )
        )
    return parts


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
            canonical,
            parse_bounded_json(fact["payload_json"], maximum_bytes=32_768),
        )
        if canonical.payload["approval_id"] != approval_id:
            raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
    if canonical is None:
        if row is not None:
            raise ToolApprovalPersistenceError("approval_event_lineage_missing")
        return None
    brane = _one(groups, "approval_brane")
    brane = None if brane is None else Brane(**brane)
    if (
        brane is None
        or brane.brane_type != canonical.payload["schema_id"]
        or brane.source_event_id != rows[0]["id"]
    ):
        raise ToolApprovalPersistenceError("approval_brane_mismatch")
    # Allowance and remembered-consent validation stay with their native owners.
    if type(groups) is _StatementGroups and (canonical.delegated or canonical.remembered):
        raise _NeedsConsentHistory
    if canonical.delegated:
        store._delegations.require_operation(canonical)
    if canonical.remembered:
        store._remembered.require_operation(canonical)
    if row is None:
        raise ToolApprovalPersistenceError("approval_projection_missing")
    projected = ToolOperationApproval(
        parse_bounded_json(row["record_json"], maximum_bytes=16_384, require_canonical=True),
    )
    if (
        projected.payload != canonical.payload
        or row["source_event_id"] != rows[-1]["id"]
        or row["record_digest"] != canonical.digest
        or any(
            row[key] != canonical.payload[key]
            for key in (
                "approval_id",
                "run_id",
                "source_model_move_id",
                "state",
                "revision",
            )
        )
    ):
        raise ToolApprovalPersistenceError("approval_projection_mismatch")
    return canonical


class _StatementGroups(dict):
    """These rows belong to a single SELECT and cannot start another query."""


class _NeedsConsentHistory(Exception):
    """An allowance or remembered consent needs the ordinary multi-read owner."""


def read_committed_tool_receipt(provider, history, identity, *, approval, dialect):
    from branespace.data_layer.common.transactions.fact_readers import (
        MAX_FACT_ROWS,
        closed_payload_rows,
        installed_fact_components,
    )
    from branespace.data_layer.common.transactions.observations import fixed_storage_acquisition
    from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

    require_correlation_id(identity)
    acquisition = fixed_storage_acquisition(
        provider, dialect=dialect, expected_history=history, single_statement=True
    )
    with acquisition as session:
        store = session.tool_approvals if approval else session.tool_invocations
        native = modules.get(type(store).__module__)
        readers = getattr(native, "_APPROVAL_READERS" if approval else "_READBACK_READERS", ())
        if not readers or type(store) is not readers[0][0]:
            return NotImplemented
        if approval:
            if not native_readers_match((store, store._branes), readers, session._connection):
                return NotImplemented
            parts, maximum = _approval_parts(identity, dialect, native._APPROVAL_LINEAGE_SQL), 6
        else:
            if store._connection is not session._connection or not _native_readers(store, readers):
                return NotImplemented
            parts, maximum = _parts(identity, dialect, lineage_sql=store._lineage_sql()), _MAX_ROWS
        with store._read_boundary():
            _, _, rows = closed_payload_rows(
                session,
                installed_fact_components(dialect),
                history,
                parts,
                previous_clock=None,
                maximum_rows=MAX_FACT_ROWS,
                retain=False,
            )
            groups = _StatementGroups(_groups(rows, maximum))
            try:
                return (
                    _approval(store, identity, groups)
                    if approval
                    else store._read(identity, _acquired=groups)
                )
            except _NeedsConsentHistory:
                return NotImplemented


def _native_readers(store, implementations):
    if not native_readers_match((store, store._approvals), implementations[:2], store._connection):
        return False
    owners = (
        store,
        store._approvals,
        store._approvals._branes,
        store._branes,
        store._relations,
        store._runtime,
        store._approvals._delegations,
        store._approvals._remembered,
    )
    if not native_readers_match(owners, implementations[:8], store._connection):
        return False
    nested = (
        store._approvals._delegations._events,
        store._approvals._delegations._branes,
        store._approvals._remembered._events,
        store._approvals._remembered._branes,
    )
    if not native_readers_match(nested, implementations[8:], store._connection):
        return False
    return store._approvals._transactions is store._transactions


def read_invocation_rows(store, invocation_id, *, dialect, implementations, lineage_sql):
    if not _native_readers(store, implementations):
        return None

    def acquire():
        selected = _entry_readback(store)
        if selected is not None and (
            selected.selection.invocation_id,
            selected.selection.lineage_sql,
        ) == (invocation_id, lineage_sql):
            return _groups(selected.records, _MAX_ROWS)
        return _records(store._connection, invocation_id, dialect, lineage_sql=lineage_sql)

    def approval_inputs(groups):
        targets = tuple(
            row["target_id"]
            for row in groups["participant"]
            if row["role"] == "operation_approval" and row["target_type"] == "brane"
        )
        if len(targets) != 1:
            return {}
        fields = {key: groups[key] for key in ("approval", "approval_event", "approval_brane")}
        return {("tool_approvals", ("readback_groups", targets[0], dialect)): fields}

    observed = _phase_records(store)
    if observed is None:
        return acquire()
    return observed.read(
        ("tool_invocations", ("readback_groups", invocation_id, lineage_sql)),
        acquire,
        related=approval_inputs,
    )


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
        targets = tuple(
            row["target_id"]
            for row in groups["participant"]
            if row["role"] == role and row["target_type"] == kind
        )
        if targets != (expected,):
            raise ToolInvocationPersistenceError("tool_invocation_causality_missing")
    brane, relation, move = (
        _one(groups, kind) for kind in ("invocation_brane", "relation", "move")
    )
    if relation is not None:
        relation = Relation(
            **relation,
            participants=tuple(
                RelationParticipant(
                    **{key: value for key, value in row.items() if key != "relation_id"}
                )
                for row in groups["participant"]
            ),
        )
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.runtime.store import move_from_row
    else:
        move_from_row = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")._move
    return (
        None if brane is None else Brane(**brane),
        relation,
        _approval(store._approvals, reservation.approval.payload["approval_id"], groups),
        None if move is None else move_from_row(move),
    )
