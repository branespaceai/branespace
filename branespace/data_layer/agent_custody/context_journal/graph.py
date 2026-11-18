"""Persist the fixed operation graph without rereading its new intermediate rows."""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_BRANE
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _insert(phase, dialect, table, columns, values):
    """Private constant-sized rows; no caller-selected SQL, table or column."""
    phase.require_scope(phase.scope)
    connection = phase.session._connection
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    parameters, groups = {}, []
    for index, row in enumerate(values):
        names = tuple(f"r{index}_{column}" for column in columns)
        parameters.update(zip(names, row, strict=True))
        groups.append("(" + ",".join(bind(name) for name in names) + ")")
    table_name = f"[__core__].[{table}]" if dialect == "sqlserver" else table
    prefix = "INSERT INTO " + table_name + " (" + ",".join(columns) + ") "
    if dialect == "sqlserver":
        native = import_module("branespace.data_layer.sqlserver.database.statements")
        records = native.rows(connection,
            "DECLARE @written TABLE (id nvarchar(512)); " + prefix
            + "OUTPUT INSERTED." + columns[0] + " INTO @written VALUES " + ",".join(groups)
            + "; SELECT COUNT(*) AS affected FROM @written", parameters)
        count = records[0]["affected"] if len(records) == 1 else None
    else:
        statement = prefix + (
            " UNION ALL ".join("SELECT " + group[1:-1] + " FROM dual" for group in groups)
            if dialect == "oracle" else "VALUES " + ",".join(groups)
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
    _insert(phase, dialect, "branes", ("id", "brane_type", "source_event_id"), (
        (operation_id, CONTEXT_OPERATION_BRANE, creation.id),
    ))
    _insert(phase, dialect, "relations", ("id", "relation_type", "source_event_id", "weight", "schema_version"),
        tuple((identity, kind, event.id, 1.0, 1) for identity, kind, event, _ in relations))
    _insert(phase, dialect, "relation_participants", ("relation_id", "position", "role", "target_type", "target_id"),
        tuple((identity, p.position, p.role, p.target_type.value, p.target_id)
              for identity, _, _, participants in relations for p in participants))
    _insert(phase, dialect, "resource_ownerships", (
        "resource_id", "principal_id", "private_space_id", "ownership_relation_id", "source_event_id",
    ), ((operation_id, command.principal.principal_id, command.principal.private_space_id,
         relations[0][0], relations[0][2].id),))
    if dialect == "sqlite":
        # Native adapters derive adjacency from participants. SQLite maintains
        # its existing projection in one statement for the two exact relations.
        with closing(phase.session._connection.execute(
            "INSERT INTO relation_adjacency (anchor_target_type,anchor_target_id,relation_type,"
            "source_event_sequence,relation_id,peer_role,peer_target_type,peer_target_id,"
            "relation_created_at,source_event_id) "
            "SELECT a.target_type,a.target_id,r.relation_type,e.sequence,r.id,b.role,"
            "b.target_type,b.target_id,r.created_at,e.id FROM relations r "
            "JOIN events e ON e.id=r.source_event_id "
            "JOIN relation_participants a ON a.relation_id=r.id "
            "JOIN relation_participants b ON b.relation_id=r.id AND b.position<>a.position "
            "WHERE r.id IN (?,?)", (relations[0][0], relations[1][0]),
        )) as cursor:
            if cursor.rowcount != 8:
                raise TransactionScopeError("Context graph adjacency is incomplete.")


_GRAPH_IMPLEMENTATIONS = capture_command_implementations(globals())
