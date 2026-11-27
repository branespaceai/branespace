"""Committed SQL Server mutation revision plus non-rollback session activity."""

from hashlib import sha256

from branespace.data_layer.sqlserver.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.sqlserver.database.statements import execute, row, rows


def _name(table):
    return "core_changed_" + sha256(table.encode()).hexdigest()[:16]


def _definition(table):
    return (
        "CREATE OR ALTER TRIGGER "
        + _name(table)
        + " ON "
        + table
        + " AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; "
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


def revision_query_parts():
    """Compose the clock only inside an eligible, owned fixed read."""
    return (
        ["committed_change_input AS (SELECT 1 AS singleton)"],
        [
            "SELECT 'committed_change' AS record_role,'1' AS record_key,"
            "CAST(NULL AS int) AS record_position FROM committed_change_input"
        ],
        [
            "committed_clock.revision AS committed_change_revision",
            "CASE WHEN k.record_role='committed_change' THEN CONCAT(DB_NAME(),'.',SCHEMA_NAME()) "
            "END AS committed_change_namespace",
        ],
        [
            "LEFT JOIN sqlserver_storage_changes committed_clock "
            "ON k.record_role='committed_change' AND committed_clock.singleton=1"
        ],
        {},
    )


def decode_revision(records):
    """Decode raw clock evidence; native witness custody remains independent."""
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    records = tuple(records)
    if len(records) != 1:
        raise TransactionScopeError("Committed-change evidence is missing or ambiguous.")
    record = records[0]
    try:
        namespace = record["committed_change_namespace"]
        revision = record["committed_change_revision"]
        selector = record["record_role"], record["record_key"], record["record_position"]
    except KeyError, TypeError:
        raise TransactionScopeError("Committed-change evidence is invalid.") from None
    if (
        selector != ("committed_change", "1", None)
        or type(namespace) is not str
        or not namespace
        or type(revision) is not int
        or revision < 0
    ):
        raise TransactionScopeError("Committed-change evidence is invalid.")
    return namespace, revision


def revision_witness(connection, transactions):
    """Return the original native witness, or disable retained clock use."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None:
        return None
    return witness


def require_revision_witness(connection, transactions, witness):
    """Withhold a composed read if its original native ownership changed."""
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    if (
        witness is None
        or transactions._connection is not connection
        or transactions._scope is not None
        or transactions._observation_witness() is not witness
    ):
        raise TransactionScopeError("Committed-change observation ownership changed.")


def readonly_revision(connection, transactions):
    """Read under this phase's exact, freshly admitted structural generation."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    # The SQL Server read witness already requires the complete runtime grant
    # and trigger profile under its current phase's maintenance exclusion.
    witness = transactions._observation_witness()
    if witness is None:
        return None
    record = row(
        connection,
        "SELECT revision,CONCAT(DB_NAME(),'.',SCHEMA_NAME()) AS namespace "
        "FROM sqlserver_storage_changes WHERE singleton=1",
    )
    if (
        record is None
        or type(record["revision"]) is not int
        or record["revision"] < 0
        or type(record["namespace"]) is not str
        or not record["namespace"]
        or transactions._observation_witness() is not witness
    ):
        return None
    return record["namespace"], record["revision"]


def change_tracking_eligible(connection):
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges
    from branespace.data_layer.sqlserver.transactions.ownership import SQLServerRuntimeConnections
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if type(connection) is LeaseConnection:
        owner = getattr(connection._lease._owner, "_physical_profile_owner", None)
        if type(owner) is SQLServerRuntimeConnections and owner._revision is not None:
            return owner.clock_profile(connection)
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
        definition = _definition(table)
        expected = {
            "name": _name(table),
            "definition": definition,
            "is_disabled": False,
            "is_instead_of_trigger": False,
        }
        # The observed SQL Server 17 catalog renders CREATE OR ALTER with this prefix.
        # Admit that native rendering only; every body byte and flag stays exact.
        rendered = expected | {
            "definition": definition.replace("CREATE OR ALTER TRIGGER ", "CREATE   TRIGGER ", 1)
        }
        if programs.get(_name(table)) not in (expected, rendered):
            return False
    return True
