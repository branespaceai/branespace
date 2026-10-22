"""Dedicated SQL Server database ownership and separately restricted runtime access."""

from branespace.data_layer.sqlserver.database.connection import (
    _RECORD_PREPARATION_TABLES,
    _SUBSTRATE_TABLES,
    SQLServerDestination,
    open_connection,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

CORE_PROTECTED_TABLES = (
    "core_write_serialization",
    "managed_namespace_history",
    "managed_migration_steps",
    "core_initialization_intent",
    "core_schema_migrations",
    "core_storage_identity",
    "core_storage_history_receipts",
    "core_history_deletion_exclusions",
    "sqlserver_storage_changes",
    *sorted(_RECORD_PREPARATION_TABLES),
)
MANAGED_PROTECTED_TABLES = CORE_PROTECTED_TABLES
_FUNCTIONS = {
    "core_json_number",
    "core_json_equal",
    "core_json_type",
    "core_json_scalar",
    "core_json_fragment",
}


def _permissions(connection, name, kind):
    return {
        item["permission_name"]
        for item in rows(
            connection,
            "SELECT permission_name FROM sys.fn_my_permissions(%(name)s,%(kind)s)",
            {"name": name, "kind": kind},
        )
    }


def recovery_database(database):
    from hashlib import sha256

    return "brane_recovery_" + sha256(database.encode("ascii")).hexdigest()[:32]


def _base(connection, destination, *, operator=False):
    facts = row(
        connection,
        "SELECT DB_NAME() AS db,USER_NAME() AS principal,SCHEMA_NAME() AS namespace,"
        "ORIGINAL_LOGIN() AS login,CASE WHEN SUSER_SID()=(SELECT owner_sid FROM "
        "sys.databases WHERE database_id=DB_ID()) THEN 1 ELSE 0 END AS owns_database,"
        "(SELECT is_trustworthy_on FROM sys.databases WHERE database_id=DB_ID()) AS trustworthy,"
        "(SELECT is_db_chaining_on FROM sys.databases WHERE database_id=DB_ID()) AS chaining",
    )
    if facts != {
        "db": destination.database,
        "principal": "dbo" if operator else destination.user,
        "namespace": "dbo",
        "login": destination.user,
        "owns_database": 1 if operator else 0,
        "trustworthy": False,
        "chaining": False,
    }:
        raise CoreStorageUnavailable(
            "SQL Server requires its exact dedicated database owner/runtime."
        )
    if not _permissions(connection, None, "SERVER") <= {"CONNECT SQL", "VIEW ANY DATABASE"}:
        raise CoreStorageUnavailable("SQL Server account has unrelated server authority.")
    if not operator:
        # Public metadata permissions expose definitions, never key material.
        allowed = {
            "CONNECT",
            "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION",
            "VIEW ANY COLUMN MASTER KEY DEFINITION",
        }
        if not _permissions(connection, None, "DATABASE") <= allowed:
            raise CoreStorageUnavailable("SQL Server runtime has database maintenance authority.")
    other_databases = rows(
        connection,
        "SELECT name,CASE WHEN owner_sid=SUSER_SID() THEN 1 ELSE 0 END AS owned "
        "FROM sys.databases WHERE database_id>4 AND database_id<>DB_ID() AND HAS_DBACCESS(name)=1",
    )
    if any(
        not operator or item != {"name": recovery_database(destination.database), "owned": 1}
        for item in other_databases
    ):
        raise CoreStorageUnavailable("SQL Server account can access an unrelated database.")
    roles = rows(
        connection,
        "SELECT p.name,p.is_fixed_role FROM sys.database_role_members m JOIN sys.database_principals p "
        "ON p.principal_id=m.role_principal_id WHERE m.member_principal_id=USER_ID()",
    )
    if any(not operator or item != {"name": "db_owner", "is_fixed_role": True} for item in roles):
        raise CoreStorageUnavailable("SQL Server account must not inherit application roles.")
    if rows(
        connection,
        "SELECT s.name AS namespace,o.name FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id "
        "WHERE o.is_ms_shipped=0 AND o.schema_id<>SCHEMA_ID()",
    ):
        raise CoreStorageUnavailable("SQL Server database contains an unrelated schema's objects.")


def require_runtime_privileges(connection, runtime):
    _base(connection, runtime)
    if not _permissions(connection, runtime.namespace, "SCHEMA") <= {"VIEW DEFINITION"}:
        raise CoreStorageUnavailable("SQL Server runtime has schema mutation authority.")
    objects = rows(
        connection,
        "SELECT name,RTRIM(type) AS type FROM sys.objects "
        "WHERE schema_id=SCHEMA_ID() AND is_ms_shipped=0 AND type IN ('U','V','P','FN','IF','TF')",
    )
    tables = {item["name"] for item in objects if item["type"] == "U"}
    record_tables = set()
    if tables >= _RECORD_PREPARATION_TABLES:
        record_tables = _prepared_tables(connection)
    for item in objects:
        name = item["name"]
        if name in _FUNCTIONS and item["type"] == "FN":
            allowed = {"EXECUTE", "VIEW DEFINITION"}
        elif name in _SUBSTRATE_TABLES and item["type"] == "U":
            allowed = {"SELECT", "VIEW DEFINITION"}
            if name not in CORE_PROTECTED_TABLES:
                allowed |= {"INSERT"} if name == "events" else {"INSERT", "UPDATE", "DELETE"}
        elif name in record_tables and item["type"] == "U":
            allowed = {"SELECT", "INSERT", "VIEW DEFINITION"}
        else:
            raise CoreStorageUnavailable("SQL Server runtime object inventory differs.")
        if not _permissions(connection, runtime.namespace + "." + name, "OBJECT") <= allowed:
            raise CoreStorageUnavailable("SQL Server runtime object authority is excessive.")


def _prepared_tables(connection):
    from contextlib import nullcontext

    from branespace.data_layer.sqlserver.extensions.record_recovery import admitted_catalog
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

    scope = (
        nullcontext()
        if in_transaction(connection)
        else SQLServerUnitOfWork(connection, readonly=True).read_snapshot()
    )
    with scope:
        catalog = admitted_catalog(connection)
        return {name for item in catalog["record_fields"] for name in item["tables"]}


def _require_operator(connection):
    # Native RESTORE requires the recorded database owner, not membership in
    # db_owner. No server-wide create/restore role belongs to this account.
    _base(connection, connection.destination, operator=True)


def require_maintenance_privileges(connection, _runtime):
    """Observe preprovisioned database ownership without granting it."""
    _require_operator(connection)


def probe_initialization_credentials(operator, runtime):
    if (
        type(operator) is not SQLServerDestination
        or type(runtime) is not SQLServerDestination
        or operator.user == runtime.user
        or any(
            getattr(operator, k) != getattr(runtime, k)
            for k in (
                "host",
                "port",
                "database",
                "namespace",
                "tls_trust",
                "tls_server_name",
                "local_tcp",
            )
        )
    ):
        raise CoreStorageUnavailable(
            "SQL Server setup requires separate accounts on the exact target."
        )
    with open_connection(operator, namespace_required=False) as connection:
        _require_operator(connection)
        if rows(connection, "SELECT name FROM sys.objects WHERE is_ms_shipped=0"):
            raise CoreStorageUnavailable("SQL Server setup requires an empty dedicated database.")
    with open_connection(runtime, namespace_required=False) as connection:
        require_runtime_privileges(connection, runtime)


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    from branespace.data_layer.sqlserver.database.catalog import identifier

    _require_operator(connection)
    if (
        in_transaction(connection)
        or connection.destination.user == runtime.user
        or any(
            getattr(connection.destination, k) != getattr(runtime, k)
            for k in ("host", "port", "database", "namespace")
        )
    ):
        raise CoreStorageUnavailable(
            "SQL Server grants require idle operator custody on the exact target."
        )
    tables = {
        item["name"]
        for item in rows(connection, "SELECT name FROM sys.tables WHERE schema_id=SCHEMA_ID()")
    }
    record_tables = _prepared_tables(connection)
    if tables != _SUBSTRATE_TABLES | record_tables:
        raise CoreStorageUnavailable("SQL Server grant inventory differs.")
    account = identifier(runtime.user)
    namespace = identifier(runtime.namespace)
    execute(connection, "GRANT VIEW DEFINITION ON SCHEMA::" + namespace + " TO " + account)
    for table in sorted(tables):
        privileges = (
            "SELECT"
            if table in protected_tables
            else (
                "SELECT, INSERT"
                if table == "events" or table in record_tables
                else "SELECT, INSERT, UPDATE, DELETE"
            )
        )
        execute(
            connection,
            "GRANT "
            + privileges
            + " ON OBJECT::"
            + namespace
            + "."
            + identifier(table)
            + " TO "
            + account,
        )
    for name in sorted(_FUNCTIONS):
        execute(
            connection,
            "GRANT EXECUTE ON OBJECT::" + namespace + "." + identifier(name) + " TO " + account,
        )
    with open_connection(runtime) as check:
        require_runtime_privileges(check, runtime)
