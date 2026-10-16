"""Committed SQL Server mutation revision plus non-rollback session activity."""

from hashlib import sha256

from branespace.data_layer.sqlserver.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.sqlserver.database.statements import execute, rows


def _name(table):
    return "core_changed_" + sha256(table.encode()).hexdigest()[:16]


def _definition(table):
    return (
        "CREATE TRIGGER "
        + _name(table)
        + " ON "
        + table
        + " AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; "
        "IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; "
        "UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; "
        "IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; "
        "DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context b"
        "inary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END"
    )


def change_tracking_statements(*, tables=_SUBSTRATE_TABLES):
    return tuple(_definition(table) for table in sorted(tables - {"sqlserver_storage_changes"}))


def install_change_tracking(connection):
    for statement in change_tracking_statements():
        execute(connection, statement)


def change_tracking_eligible(connection):
    from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    try:
        require_runtime_privileges(connection, connection.destination)
    except CoreStorageUnavailable:
        return False
    programs = {
        item["name"]: item
        for item in rows(
            connection,
            "SELECT t.name,m.definition,t.is_disabled,t.is_instead_of_trigger "
            "FROM sys.triggers t JOIN sys.sql_modules m ON m.object_id=t.object_id JOIN"
            " sys.objects o ON o.object_id=t.object_id WHERE o.schema_id=SCHEMA_ID()",
        )
    }
    for table in _SUBSTRATE_TABLES - {"sqlserver_storage_changes"}:
        if programs.get(_name(table)) != {
            "name": _name(table),
            "definition": _definition(table),
            "is_disabled": False,
            "is_instead_of_trigger": False,
        }:
            return False
    return True
