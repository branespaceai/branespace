"""Persist the fixed operation graph without rereading its new intermediate rows."""

from contextlib import closing
from importlib import import_module
from itertools import batched

from branespace.data_layer.common.agent_custody.graph_sets import write
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_BRANE
from branespace.kernel.domain.substrate.branes import RelationDraft
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _insert(phase, dialect, table, columns, values):
    """Private constant-sized rows; no caller-selected SQL, table or column."""
    phase.require_scope(phase.scope)
    connection = phase.session._connection
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    parameters, groups = {}, []
    for index, row in enumerate(values):
        names = tuple(f"r{index}_{column}" for column in columns)
        parameters.update(zip(names, row, strict=True))
        groups.append("(" + ",".join(bind(name) for name in names) + ")")
    table_name = f"[__core__].[{table}]" if dialect == "sqlserver" else table
    prefix = "INSERT INTO " + table_name + " (" + ",".join(columns) + ") "
    if dialect == "sqlserver":
        native = import_module("branespace.data_layer.sqlserver.database.statements")
        records = native.rows(
            connection,
            "DECLARE @written TABLE (id nvarchar(512)); "
            + prefix
            + "OUTPUT INSERTED."
            + columns[0]
            + " INTO @written VALUES "
            + ",".join(groups)
            + "; SELECT COUNT(*) AS affected FROM @written",
            parameters,
        )
        count = records[0]["affected"] if len(records) == 1 else None
    else:
        statement = prefix + (
            " UNION ALL ".join("SELECT " + group[1:-1] + " FROM dual" for group in groups)
            if dialect == "oracle"
            else "VALUES " + ",".join(groups)
        )
        if dialect in ("sqlite", "postgresql"):
            with closing(connection.execute(statement, parameters)) as cursor:
                count = cursor.rowcount
        else:
            native = import_module(f"branespace.data_layer.{dialect}.database.statements")
            count = native.execute(connection, statement, parameters)
    if count != len(values):
        raise TransactionScopeError("Context graph projection has an incomplete row set.")


def project_operation(phase, command, operation_id, creation, relations, *, dialect):
    _insert(
        phase,
        dialect,
        "branes",
        ("id", "brane_type", "source_event_id"),
        ((operation_id, CONTEXT_OPERATION_BRANE, creation.id),),
    )
    write_links(
        phase,
        dialect,
        (
            (identity, kind, event.id, participants)
            for identity, kind, event, participants in relations
        ),
    )
    _insert(
        phase,
        dialect,
        "resource_ownerships",
        (
            "resource_id",
            "principal_id",
            "private_space_id",
            "ownership_relation_id",
            "source_event_id",
        ),
        (
            (
                operation_id,
                command.principal.principal_id,
                command.principal.private_space_id,
                relations[0][0],
                relations[0][2].id,
            ),
        ),
    )


def write_links(phase, dialect, links):
    """The outer Context operation already owns rollback and its canonical source receipts."""
    phase.require_scope(phase.scope)
    writer = write.RelationProjectionWriter(
        phase.session._connection, phase.session.transactions, dialect
    )
    for batch in batched(links, 100, strict=False):
        rows = tuple(
            (identity, source, RelationDraft(kind, participants))
            for identity, kind, source, participants in batch
        )
        write._project_headers_and_participants(writer, rows)


_GRAPH_IMPLEMENTATIONS = capture_command_implementations(globals())
