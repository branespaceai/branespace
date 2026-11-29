"""Bounded independent event windows under the caller's existing native owner."""

import json
from importlib import import_module
from uuid import uuid4

from branespace.data_layer.common.agent_custody.graph_sets.read import _rows
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    _graph_bind,
    _graph_insert,
    _graph_rows,
    _graph_table,
)
from branespace.data_layer.common.transactions.observations import prompt_domain_command
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.events import EventValidationError, validate_event_payload
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_CORRELATIONS = (
    "move_id",
    "invocation_id",
    "job_id",
    "run_id",
    "operation_id",
    "parent_operation_id",
    "capability_name",
    "agent_run_invocation_id",
    "child_model_invocation_id",
    "relation_type",
    "turn_id",
    "source_id",
    "plugin_id",
    "connection_type_id",
)


def read_agent_relation_events(connection, targets, *, dialect, decode):
    """Canonical single-Move relation facts, including missing projections.

    The candidate table comes from event participants, never relation rows.
    Canonical validators still prove types, positions and complete provenance.
    Noncanonical target IDs keep the old diagnostic acquisition.
    """
    from uuid import UUID

    family = "core.move.attempted_model_inference"
    identities = tuple(sorted({identity for _, identity in targets}))
    try:
        if any(str(UUID(identity)) != identity for identity in identities):
            raise ValueError
    except ValueError, TypeError, AttributeError:
        identities = None
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    found = {}
    batches = (
        (None,)
        if identities is None
        else tuple(identities[offset : offset + 100] for offset in range(0, len(identities), 100))
    )
    for batch in batches:
        after = 0
        while True:
            values = {"agent_relation_family": family, "agent_relation_after": after}
            predicate = "e.event_type='kernel.relation.created' AND e.sequence>" + bind(
                "agent_relation_after"
            )
            if batch is None:
                family_match = _correlation(
                    "relation_type", bind("agent_relation_family"), dialect, family
                )
                predicate += " AND " + family_match.replace("payload_json", "e.payload_json")
            else:
                values.pop("agent_relation_family")
            if batch is not None:
                keys = {f"agent_target_{i}": identity for i, identity in enumerate((*batch, "?"))}
                values.update(keys)
                predicate += (
                    " AND e.sequence IN (SELECT event_sequence FROM agent_relation_targets "
                    "WHERE target_id IN ("
                )
                predicate += ",".join(bind(name) for name in keys) + "))"
            sql = (
                "SELECT "
                + ("TOP (256) " if dialect == "sqlserver" else "")
                + "e.* FROM events e WHERE "
            )
            sql += predicate + " ORDER BY e.sequence"
            if dialect == "oracle":
                sql += " FETCH FIRST 256 ROWS ONLY"
            elif dialect != "sqlserver":
                sql += " LIMIT 256"
            records = _rows(connection, sql, values, dialect)
            for record in records:
                event = decode(record)
                if event.sequence <= after:
                    raise EventValidationError("Agent relation event cursor did not advance.")
                after = event.sequence
                found[event.id] = event
            if len(records) < 256:
                break
    return tuple(sorted(found.values(), key=lambda event: event.sequence))


def _correlation(field, parameter, dialect, content=None):
    if dialect == "sqlite":
        return (
            f"json_type(payload_json, '$.{field}')='text' AND "
            f"json_extract(payload_json, '$.{field}')={parameter}"
        )
    if dialect == "postgresql":
        return (
            f"jsonb_typeof(payload_json::jsonb->'{field}')='string' AND "
            f"(payload_json::jsonb->>'{field}') COLLATE \"C\"={parameter}"
        )
    # Preserve each native adapter's exact JSON-string equality, including
    # SQL Server's padding and Oracle's typed JSON_EXISTS comparison.
    native = import_module(f"branespace.data_layer.{dialect}.substrate.events")
    placeholder = ":" + field if dialect == "oracle" else f"%({field})s"
    predicate = (
        native._correlation(field, content) if dialect == "oracle" else native._correlation(field)
    )
    return predicate.replace(placeholder, parameter)


def event_window_parts(windows, dialect):
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    parameters, ctes, selections = {}, [], []
    for index, window in enumerate(windows):

        def value(name, content, index=index):
            key = f"event_window_{index}_{name}"
            parameters[key] = content
            return bind(key)

        predicates = [
            "event_type IN ("
            + ",".join(
                value(f"kind_{position}", kind) for position, kind in enumerate(window.event_types)
            )
            + ")"
            if window.event_types
            else "1=0"
        ]
        for field in _CORRELATIONS:
            if (content := getattr(window, field)) is not None:
                predicates.append(_correlation(field, value(field, content), dialect, content))
        if window.after_sequence is not None:
            predicates.append("sequence>" + value("after_sequence", window.after_sequence))
        selected = "SELECT sequence FROM events WHERE " + " AND ".join(predicates)
        selected += " ORDER BY sequence DESC" if window.latest else " ORDER BY sequence"
        if dialect == "sqlserver":
            selected = selected.replace("SELECT ", f"SELECT TOP ({window.limit}) ", 1)
        elif dialect == "oracle":
            selected += f" FETCH FIRST {window.limit} ROWS ONLY"
        else:
            selected += f" LIMIT {window.limit}"
        ctes.append(f"event_window_{index} AS ({selected})")
        selections.append(f"SELECT {index} AS window_index,sequence FROM event_window_{index}")
    ctes.append("event_windows AS (" + " UNION ALL ".join(selections) + ")")
    return ctes, parameters


def _query(windows, dialect):
    ctes, parameters = event_window_parts(windows, dialect)
    # Union only bounded sequence keys; do not union/cast Oracle CLOB payloads.
    return (
        "WITH "
        + ",".join(ctes)
        + " SELECT w.window_index,e.sequence,e.id,e.event_type,e.actor_id,e.source,"
        "e.payload_json,e.created_at FROM event_windows w JOIN events e ON e.sequence=w.sequence "
        "ORDER BY w.window_index,e.sequence",
        parameters,
    )


def read_event_windows(connection, windows, *, dialect, decode):
    """One native query per 16 windows, at most 4096 rows.

    No cache or new acquisition: repeated calls see preceding writes. Empty
    groups and overlapping selections keep their input positions and evidence.
    """
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Event window adapter is unavailable.")
    if type(windows) is not tuple or any(type(window) is not EventReadWindow for window in windows):
        raise ValueError("Event windows require exact typed selections.")
    for window in windows:
        window.__post_init__()
    results = []
    for offset in range(0, len(windows), 16):
        batch = windows[offset : offset + 16]
        groups = [[] for _ in batch]
        sql, parameters = _query(batch, dialect)
        for row in _rows(connection, sql, parameters, dialect):
            index = row["window_index"]
            if not 0 <= index < len(batch):
                raise EventValidationError("Event window result is invalid.")
            group, window = groups[index], batch[index]
            event = decode(row)
            if len(group) >= window.limit or event.sequence <= (
                group[-1].sequence if group else window.after_sequence or 0
            ):
                raise EventValidationError("Event window bound or ordering is invalid.")
            group.append(event)
        results.extend(tuple(group) for group in groups)
    return tuple(results)


def original_event_store(writer, store):
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    dialect = writer.dialect
    native = import_module(
        f"branespace.data_layer.{dialect}.substrate.events"
        + (".store" if dialect == "sqlite" else "")
    )
    name = {
        "sqlite": "SQLite",
        "postgresql": "PostgreSQL",
        "mysql": "MySQL",
        "oracle": "Oracle",
        "sqlserver": "SQLServer",
    }[dialect]
    return (
        type(store) is getattr(native, name + "EventStore")
        and store._connection is writer.connection
        and command_implementations_current(
            native._EVENT_COMMAND_IMPLEMENTATIONS, participants=(store,)
        )
    )


def prepare_relation_events(writer, store, prepared):
    """Detach the canonical event envelopes for the original native projection writer."""
    if not original_event_store(writer, store):
        return None
    allowed = {(RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE)}
    values = []
    for _, fields in prepared:
        row = _ordered_values(writer.dialect, (fields,), allowed)
        if row is None:
            return None
        values.append(row[0])
    return tuple(values)


def runtime_event_kinds(events, *, terminal=False, parents=False):
    expected = (
        JOB_CREATED_EVENT_TYPE,
        JOB_STATE_CHANGED_EVENT_TYPE,
        RUN_CREATED_EVENT_TYPE,
        RUN_STATE_CHANGED_EVENT_TYPE,
        MOVE_CREATED_EVENT_TYPE,
        MOVE_STATE_CHANGED_EVENT_TYPE,
    )
    if parents:
        expected = expected[:4]
    elif terminal:
        expected = (
            MOVE_STATE_CHANGED_EVENT_TYPE,
            RUN_STATE_CHANGED_EVENT_TYPE,
            JOB_STATE_CHANGED_EVENT_TYPE,
        )
    if tuple(event["event_type"] for event in events) != expected:
        raise TransactionScopeError("Runtime lifecycle event order is incomplete.")
    return {(kind, RUNTIME_EVENT_SOURCE) for kind in expected}


def append_runtime_events(writer, store, events, *, terminal=False):
    allowed = runtime_event_kinds(events, terminal=terminal)
    ids = _append_ordered(writer, store, events, allowed=allowed)
    if ids is None:
        for event in events:
            store.append(**event)
        return
    # Runtime command callers discard the individual appender results. Still
    # verify the complete canonical order and fields in one native readback.
    from branespace.data_layer.common.agent_custody.graph_sets.write import _require_event_receipt

    parameters = {f"id{i}": value for i, value in enumerate(ids)}
    selected = ",".join(_graph_bind(writer, key) for key in parameters)
    rows = _graph_rows(
        writer,
        "SELECT id,sequence AS event_sequence,event_type,actor_id,source,"
        "payload_json,created_at AS event_created_at FROM "
        + _graph_table(writer, "events")
        + " WHERE id IN ("
        + selected
        + ") ORDER BY sequence",
        parameters,
    )
    if tuple(row["id"] for row in rows) != ids:
        raise TransactionScopeError("Runtime lifecycle differs from its event receipts.")
    sequence = 0
    for identity, row, expected_event in zip(ids, rows, events, strict=True):
        sequence = _require_event_receipt(row, identity, expected_event, sequence)


def _ordered_values(dialect, events, allowed):
    values = []
    size = 0
    for fields in events:
        kind, source, payload = fields["event_type"], fields["source"], fields["payload"]
        if (kind, source) not in allowed:
            return None
        validate_event_payload(kind, source, payload)
        encoded = json.dumps(
            to_json_compatible(payload),
            ensure_ascii=dialect == "sqlite",
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        size += len(encoded.encode("utf-8"))
        if size > 256 * 1024:
            # Large valid individual events keep their adapter's existing binding path.
            return None
        values.append((str(uuid4()), kind, fields["actor_id"], source, encoded))
    return tuple(values)


def _append_ordered(writer, store, events, *, allowed):
    dialect = writer.dialect
    values = _ordered_values(dialect, events, allowed)
    if values is None:
        return None
    if dialect != "sqlite":
        writer.transactions.require_writable(writer.connection)
    # An enclosing classified command may lend these fragments its own domains.
    # Otherwise the graph writer conservatively invalidates all prior observations.
    preserved = frozenset.intersection(
        *(
            frozenset(
                store._prompt_event_preserved(
                    fields["event_type"],
                    fields["source"],
                    fields["payload"],
                )
            )
            for fields in events
        )
    )
    with prompt_domain_command(writer.transactions, preserved=preserved):
        write_ordered_values(writer, values)
    return tuple(row[0] for row in values)


def write_ordered_values(writer, values):
    if writer.dialect in {"oracle", "sqlserver"}:
        _ordered_server_batch(writer, values)
    else:
        _graph_insert(
            writer, "events", ("id", "event_type", "actor_id", "source", "payload_json"), values
        )


def ordered_server_statements(writer, values):
    # SQL Server's INSTEAD OF trigger allocates event sequences. Each row traverses
    # that allocator in input order. Oracle uses the same order in its PL/SQL block.
    columns = ("id", "event_type", "actor_id", "source", "payload_json")
    prefix = (
        "INSERT INTO " + _graph_table(writer, "events") + " (" + ",".join(columns) + ") VALUES ("
    )
    statements, parameters, payloads = [], {}, []
    for index, row in enumerate(values):
        keys = tuple(f"e{index}_{column}" for column in columns)
        parameters.update(zip(keys, row, strict=True))
        statements.append(prefix + ",".join(_graph_bind(writer, key) for key in keys) + ");")
        payloads.append(keys[-1])
    return statements, parameters, tuple(payloads)


def _ordered_server_batch(writer, values):
    statements, parameters, payloads = ordered_server_statements(writer, values)
    if writer.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import execute

        execute(
            writer.connection,
            "BEGIN " + " ".join(statements) + " END;",
            parameters,
            clob_parameters=tuple(payloads),
        )
    else:
        receipt = _graph_rows(writer, " ".join(statements) + " SELECT 1 AS complete", parameters)
        if len(receipt) != 1 or receipt[0]["complete"] != 1:
            raise TransactionScopeError("Ordered event submission is unconfirmed.")
