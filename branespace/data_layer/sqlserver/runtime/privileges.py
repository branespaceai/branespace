"""Dedicated SQL Server database ownership and separately restricted runtime access."""

from branespace.data_layer.sqlserver.database.connection import (
    _RECORD_PREPARATION_TABLES,
    _SUBSTRATE_TABLES,
    _SUBSTRATE_VIEWS,
    SQLServerDestination,
    open_connection,
)
from branespace.data_layer.sqlserver.database.statements import execute, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

CORE_PROTECTED_TABLES = (
    "notification_projection_state",
    "local_identity_fact_state",
    "scoped_grant_fact_state",
    "scoped_grant_invalid_state",
    "settings_fact_state",
    "scheduled_current_events",
    "conversation_intake_heads",
    "conversation_turn_heads",
    "worker_wake_state",
    "turn_projection_changes",
    "input_projection_changes",
    "event_type_heads",
    "job_event_heads",
    "agent_relation_targets",
    "agent_job_invocations",
    "conversation_relevance_state",
    "oauth_ceremony_projection_state",
    "oauth_resource_use_projection_state",
    "routing_profile_projection_state",
    "core_schema_current",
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
    "core_scoped_grant_coordinate",
    "core_context_operation_coordinate",
    "core_event_selector_prefix",
}


def recovery_database(database):
    from hashlib import sha256

    return "brane_recovery_" + sha256(database.encode("ascii")).hexdigest()[:32]


def _require_base(facts, destination, *, operator=False):
    if facts["identity"] != {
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
    if not facts["permissions"]["SERVER"] <= {"CONNECT SQL", "VIEW ANY DATABASE"}:
        raise CoreStorageUnavailable("SQL Server account has unrelated server authority.")
    if not operator:
        # Public metadata permissions expose definitions, never key material.
        allowed = {
            "CONNECT",
            "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION",
            "VIEW ANY COLUMN MASTER KEY DEFINITION",
        }
        if not facts["permissions"]["DATABASE"] <= allowed:
            raise CoreStorageUnavailable("SQL Server runtime has database maintenance authority.")
    if any(
        not operator or item != {"name": recovery_database(destination.database), "owned": 1}
        for item in facts["databases"]
    ):
        raise CoreStorageUnavailable("SQL Server account can access an unrelated database.")
    if any(
        not operator or item != {"name": "db_owner", "is_fixed_role": True}
        for item in facts["roles"]
    ):
        raise CoreStorageUnavailable("SQL Server account must not inherit application roles.")
    if facts["foreign_objects"]:
        raise CoreStorageUnavailable("SQL Server database contains an unrelated schema's objects.")


# Native scope evaluation stays authoritative. The ordinary restricted account
# has only direct positive object grants plus schema VIEW DEFINITION; that closed
# case can read its grant relation once instead of expanding every table column.
_SCOPE_INVENTORY = """
        SELECT 'identity' AS record_kind,v.name,v.value,
               CAST(NULL AS nvarchar(128)) AS detail,v.flag
        FROM sys.databases d CROSS APPLY (VALUES
            ('db',CONVERT(nvarchar(max),DB_NAME()) COLLATE DATABASE_DEFAULT,NULL),
            ('principal',USER_NAME(),NULL),('namespace',SCHEMA_NAME(),NULL),
            ('login',ORIGINAL_LOGIN(),NULL),
            ('owns_database',NULL,CASE WHEN d.owner_sid=SUSER_SID() THEN 1 ELSE 0 END),
            ('trustworthy',NULL,CONVERT(int,d.is_trustworthy_on)),
            ('chaining',NULL,CONVERT(int,d.is_db_chaining_on))
        ) v(name,value,flag) WHERE d.database_id=DB_ID()
        UNION ALL SELECT 'permission','SERVER',permission_name,NULL,NULL
        FROM sys.fn_my_permissions(NULL,'SERVER')
        UNION ALL SELECT 'permission','DATABASE',permission_name,NULL,NULL
        FROM sys.fn_my_permissions(NULL,'DATABASE')
        UNION ALL SELECT 'permission','SCHEMA',permission_name,NULL,NULL
        FROM sys.fn_my_permissions(SCHEMA_NAME(),'SCHEMA')
        UNION ALL SELECT 'database',name COLLATE DATABASE_DEFAULT,NULL,NULL,
            CASE WHEN owner_sid=SUSER_SID() THEN 1 ELSE 0 END
        FROM sys.databases
        WHERE database_id>4 AND database_id<>DB_ID() AND HAS_DBACCESS(name)=1
        UNION ALL SELECT 'role',p.name,NULL,NULL,CONVERT(int,p.is_fixed_role)
        FROM sys.database_role_members m JOIN sys.database_principals p
            ON p.principal_id=m.role_principal_id WHERE m.member_principal_id=USER_ID()
        UNION ALL SELECT 'foreign_object',s.name,o.name,NULL,NULL
        FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id
        WHERE o.is_ms_shipped=0 AND o.schema_id<>SCHEMA_ID()
"""
_EFFECTIVE_OBJECTS = """
        UNION ALL SELECT DISTINCT 'object',o.name,p.permission_name,RTRIM(o.type),NULL
        FROM sys.objects o OUTER APPLY sys.fn_my_permissions(
            QUOTENAME(SCHEMA_NAME(o.schema_id))+'.'+QUOTENAME(o.name),'OBJECT') p
        WHERE o.schema_id=SCHEMA_ID() AND o.is_ms_shipped=0
            AND o.type IN ('U','V','P','FN','IF','TF')
"""
_DIRECT_OBJECTS = """
        UNION ALL SELECT 'object',o.name,NULL,RTRIM(o.type),
            CASE WHEN o.principal_id IS NULL THEN 0 ELSE 1 END
        FROM sys.objects o WHERE o.schema_id=SCHEMA_ID() AND o.is_ms_shipped=0
            AND o.type IN ('U','V','P','FN','IF','TF')
        UNION ALL SELECT 'object_grant',o.name,p.permission_name,RTRIM(o.type),
            CASE WHEN p.state IN ('G','W') THEN 1 ELSE 0 END
        FROM sys.objects o JOIN sys.database_permissions p ON p.class=1 AND p.major_id=o.object_id
            JOIN sys.user_token u ON u.principal_id=p.grantee_principal_id
        WHERE o.schema_id=SCHEMA_ID() AND o.is_ms_shipped=0
            AND o.type IN ('U','V','P','FN','IF','TF')
        UNION ALL SELECT 'token',name COLLATE DATABASE_DEFAULT,type COLLATE DATABASE_DEFAULT,
            usage COLLATE DATABASE_DEFAULT,principal_id FROM sys.user_token
        UNION ALL SELECT 'exception',NULL,NULL,NULL,COUNT(*)
        FROM sys.database_permissions p
            JOIN sys.user_token u ON u.principal_id=p.grantee_principal_id
        WHERE p.state NOT IN ('G','W')
        UNION ALL SELECT 'exception',NULL,NULL,NULL,COUNT(*)
        FROM sys.server_permissions p
            JOIN sys.login_token u ON u.principal_id=p.grantee_principal_id
        WHERE p.state NOT IN ('G','W')
"""
_DIRECT_PERMISSIONS = frozenset(
    {
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "EXECUTE",
        "VIEW DEFINITION",
    }
)


def _permission_facts(records):
    facts = dict(
        identity={},
        permissions={key: set() for key in ("SERVER", "DATABASE", "SCHEMA")},
        databases=[],
        roles=[],
        foreign_objects=[],
        objects={},
    )
    for item in records:
        kind, name, value = (item[key] for key in ("record_kind", "name", "value"))
        if kind == "identity":
            if name in facts["identity"]:
                raise CoreStorageUnavailable("SQL Server native identity is ambiguous.")
            facts["identity"][name] = value if value is not None else item["flag"]
        elif kind == "permission" and name in facts["permissions"]:
            facts["permissions"][name].add(value)
        elif kind == "database":
            facts["databases"].append({"name": name, "owned": item["flag"]})
        elif kind == "role":
            facts["roles"].append({"name": name, "is_fixed_role": item["flag"]})
        elif kind == "foreign_object":
            facts["foreign_objects"].append({"namespace": name, "name": value})
        elif kind == "object":
            permissions = facts["objects"].setdefault((name, item["detail"]), set())
            if value is not None:
                permissions.add(value)
        else:
            raise CoreStorageUnavailable("SQL Server permission inventory is invalid.")
    return facts


def _direct_inventory_eligible(facts, records):
    """A closed positive-grant case, never a general permission evaluator.

    Native functions still check effective server/database/schema permissions.
    The exact self/public token and visible schema exclude role inheritance or
    hidden object grants. Denials, column REVOKE exceptions, object ownership,
    and permissions implying further rights use the complete native evaluator.
    Column grants remain in the set, including grants through public.
    """
    identity, permissions = facts["identity"], facts["permissions"]
    tokens = {
        (item["name"], item["value"], item["detail"])
        for item in records
        if item["record_kind"] == "token"
    }
    exceptions = [item["flag"] for item in records if item["record_kind"] == "exception"]
    return (
        identity["owns_database"] == 0
        and identity["principal"] == identity["login"]
        and tokens
        == {
            (identity["principal"], "SQL USER", "GRANT OR DENY"),
            ("public", "ROLE", "GRANT OR DENY"),
        }
        and not facts["roles"]
        and permissions["SERVER"] <= {"CONNECT SQL", "VIEW ANY DATABASE"}
        and permissions["DATABASE"]
        <= {
            "CONNECT",
            "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION",
            "VIEW ANY COLUMN MASTER KEY DEFINITION",
        }
        and permissions["SCHEMA"] == {"VIEW DEFINITION"}
        and exceptions == [0, 0]
        and all(item["flag"] == 0 for item in records if item["record_kind"] == "object")
        and all(
            item["flag"] == 1 and item["value"] in _DIRECT_PERMISSIONS
            for item in records
            if item["record_kind"] == "object_grant"
        )
    )


def _privilege_inventory(connection, *, native=False):
    """Read current permissions; no inventory or eligibility survives this call."""
    if native:
        return _permission_facts(rows(connection, _SCOPE_INVENTORY + _EFFECTIVE_OBJECTS))
    records = rows(connection, _SCOPE_INVENTORY + _DIRECT_OBJECTS)
    facts = _permission_facts(
        item
        for item in records
        if item["record_kind"] not in {"token", "exception", "object_grant"}
    )
    if not _direct_inventory_eligible(facts, records):
        return _privilege_inventory(connection, native=True)
    for permissions in facts["objects"].values():
        permissions.add("VIEW DEFINITION")
    for item in records:
        if item["record_kind"] == "object_grant":
            facts["objects"][item["name"], item["detail"]].add(item["value"])
    return facts


def _base(connection, destination, *, operator=False):
    _require_base(_privilege_inventory(connection, native=operator), destination, operator=operator)


def require_runtime_privileges(connection, runtime):
    facts = _privilege_inventory(connection)
    _require_base(facts, runtime)
    if not facts["permissions"]["SCHEMA"] <= {"VIEW DEFINITION"}:
        raise CoreStorageUnavailable("SQL Server runtime has schema mutation authority.")
    objects = facts["objects"]
    tables = {name for name, kind in objects if kind == "U"}
    record_tables = set()
    # Preparation history explains additional native tables. With only the
    # known Core tables, there is no additional object authority to admit.
    # Record-schema integrity remains the record owner's separate check.
    if tables - _SUBSTRATE_TABLES and tables >= _RECORD_PREPARATION_TABLES:
        record_tables = _prepared_tables(connection)
    for (name, kind), permissions in objects.items():
        if name in _FUNCTIONS and kind == "FN":
            allowed = {"EXECUTE", "VIEW DEFINITION"}
        elif name in _SUBSTRATE_VIEWS and kind == "V":
            allowed = {"SELECT", "VIEW DEFINITION"}
        elif name in _SUBSTRATE_TABLES and kind == "U":
            allowed = {"SELECT", "VIEW DEFINITION"}
            if name in {"oauth_resource_use_global", "routing_profile_global"}:
                allowed |= {"UPDATE"}
            elif name not in CORE_PROTECTED_TABLES:
                allowed |= {"INSERT"} if name == "events" else {"INSERT", "UPDATE", "DELETE"}
        elif name in record_tables and kind == "U":
            allowed = {"SELECT", "INSERT", "VIEW DEFINITION"}
        else:
            raise CoreStorageUnavailable("SQL Server runtime object inventory differs.")
        if not permissions <= allowed:
            raise CoreStorageUnavailable("SQL Server runtime object authority is excessive.")


def _prepared_tables(connection):
    from contextlib import nullcontext

    from branespace.data_layer.sqlserver.extensions.record_recovery import admitted_record_tables
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

    scope = (
        nullcontext()
        if in_transaction(connection)
        else SQLServerUnitOfWork(connection, readonly=True).read_snapshot()
    )
    with scope:
        return admitted_record_tables(connection)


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
    with open_connection(operator, namespace_required=False, setup_role="operator") as connection:
        _require_operator(connection)
        if rows(connection, "SELECT name FROM sys.objects WHERE is_ms_shipped=0"):
            raise StorageSetupProbeFailure("namespace_not_empty")
    with open_connection(runtime, namespace_required=False, setup_role="runtime") as connection:
        require_runtime_privileges(connection, runtime)


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.sqlserver.database.catalog import identifier
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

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
    views = {
        item["name"]
        for item in rows(connection, "SELECT name FROM sys.views WHERE schema_id=SCHEMA_ID()")
    }
    if views != _SUBSTRATE_VIEWS:
        raise CoreStorageUnavailable("SQL Server grant view inventory differs.")
    change = begin_profile_change(connection, "sqlserver")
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
        if table in {"oauth_resource_use_global", "routing_profile_global"}:
            privileges = "SELECT, UPDATE"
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
    for name in sorted(views):
        execute(
            connection,
            "GRANT SELECT ON OBJECT::" + namespace + "." + identifier(name) + " TO " + account,
        )
    for name in sorted(_FUNCTIONS):
        execute(
            connection,
            "GRANT EXECUTE ON OBJECT::" + namespace + "." + identifier(name) + " TO " + account,
        )
    with open_connection(runtime) as check:
        require_runtime_privileges(check, runtime)
    transactions = SQLServerUnitOfWork(connection)
    with transactions.transaction() as scope:
        complete_profile_change(
            connection, "sqlserver", change, transactions=transactions, scope=scope
        )
