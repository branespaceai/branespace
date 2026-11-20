"""Submit ordered, canonical relation-created events in their existing graph writer."""

import json
from importlib import import_module
from uuid import uuid4

from branespace.data_layer.transactions.observations import prompt_domain_command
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
from branespace.kernel.domain.substrate.events import validate_event_payload
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .write import _graph_bind, _graph_insert, _graph_rows, _graph_table


def append_relation_events(writer, store, prepared):
    """Return IDs for the existing projection readback. Substituted appenders keep scalar dispatch."""
    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    dialect = writer.dialect
    native = import_module(f"branespace.data_layer.{dialect}.substrate.events" +
                           (".store" if dialect == "sqlite" else ""))
    name = {"sqlite": "SQLite", "postgresql": "PostgreSQL", "mysql": "MySQL",
            "oracle": "Oracle", "sqlserver": "SQLServer"}[dialect]
    if (len(prepared) < 2 or type(store) is not getattr(native, name + "EventStore")
            or not command_implementations_current(native._EVENT_COMMAND_IMPLEMENTATIONS, participants=(store,))):
        return None
    return _append_ordered(writer, store, tuple(fields for _, fields in prepared),
                           allowed={(RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE)})


def append_runtime_events(writer, store, events, *, terminal=False):
    expected = (JOB_CREATED_EVENT_TYPE, JOB_STATE_CHANGED_EVENT_TYPE, RUN_CREATED_EVENT_TYPE,
                RUN_STATE_CHANGED_EVENT_TYPE, MOVE_CREATED_EVENT_TYPE, MOVE_STATE_CHANGED_EVENT_TYPE)
    if terminal:
        expected = (MOVE_STATE_CHANGED_EVENT_TYPE, RUN_STATE_CHANGED_EVENT_TYPE, JOB_STATE_CHANGED_EVENT_TYPE)
    if tuple(event["event_type"] for event in events) != expected:
        raise TransactionScopeError("Runtime lifecycle event order is incomplete.")
    ids = _append_ordered(writer, store, events, allowed={(kind, RUNTIME_EVENT_SOURCE) for kind in expected})
    if ids is None:
        for event in events:
            store.append(**event)
        return
    # Runtime command callers discard the individual appender results. Still
    # verify the complete canonical order and fields in one native readback.
    from .write import _require_event_receipt

    parameters = {f"id{i}": value for i, value in enumerate(ids)}
    selected = ",".join(_graph_bind(writer, key) for key in parameters)
    rows = _graph_rows(writer, "SELECT id,sequence AS event_sequence,event_type,actor_id,source,"
        "payload_json,created_at AS event_created_at FROM " + _graph_table(writer, "events")
        + " WHERE id IN (" + selected + ") ORDER BY sequence", parameters)
    if tuple(row["id"] for row in rows) != ids:
        raise TransactionScopeError("Runtime lifecycle differs from its event receipts.")
    sequence = 0
    for identity, row, expected_event in zip(ids, rows, events, strict=True):
        sequence = _require_event_receipt(row, identity, expected_event, sequence)


def _append_ordered(writer, store, events, *, allowed):
    dialect = writer.dialect
    values = []
    size = 0
    for fields in events:
        kind, source, payload = fields["event_type"], fields["source"], fields["payload"]
        if (kind, source) not in allowed:
            return None
        validate_event_payload(kind, source, payload)
        encoded = json.dumps(to_json_compatible(payload), ensure_ascii=dialect == "sqlite",
                             sort_keys=True, separators=(",", ":"), allow_nan=False)
        size += len(encoded.encode("utf-8"))
        if size > 256 * 1024:
            # Large valid individual events keep their adapter's existing binding path.
            return None
        values.append((str(uuid4()), kind, fields["actor_id"], source, encoded))
    if dialect != "sqlite":
        writer.transactions.require_writable(writer.connection)
    # An enclosing classified command may lend these fragments its own domains.
    # Otherwise the graph writer conservatively invalidates all prior observations.
    preserved = frozenset.intersection(*(frozenset(store._prompt_event_preserved(
        fields["event_type"], fields["source"], fields["payload"],
    )) for fields in events))
    with prompt_domain_command(writer.transactions, preserved=preserved):
        if dialect in {"oracle", "sqlserver"}:
            _ordered_server_batch(writer, values)
        else:
            _graph_insert(writer, "events", ("id", "event_type", "actor_id", "source", "payload_json"), values)
    return tuple(row[0] for row in values)


def _ordered_server_batch(writer, values):
    # SQL Server's INSTEAD OF trigger allocates event sequences. Each row traverses
    # that allocator in input order. Oracle uses the same order in its PL/SQL block.
    columns = ("id", "event_type", "actor_id", "source", "payload_json")
    prefix = "INSERT INTO " + _graph_table(writer, "events") + " (" + ",".join(columns) + ") VALUES ("
    statements, parameters, payloads = [], {}, []
    for index, row in enumerate(values):
        keys = tuple(f"e{index}_{column}" for column in columns)
        parameters.update(zip(keys, row, strict=True))
        statements.append(prefix + ",".join(_graph_bind(writer, key) for key in keys) + ");")
        payloads.append(keys[-1])
    if writer.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import execute

        execute(writer.connection, "BEGIN " + " ".join(statements) + " END;", parameters,
                clob_parameters=tuple(payloads))
    else:
        receipt = _graph_rows(writer, " ".join(statements) + " SELECT 1 AS complete", parameters)
        if len(receipt) != 1 or receipt[0]["complete"] != 1:
            raise TransactionScopeError("Ordered event submission is unconfirmed.")
