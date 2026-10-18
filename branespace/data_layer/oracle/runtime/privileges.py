"""Explicit Oracle object grants; the runtime principal cannot own or migrate Core."""

from branespace.data_layer.oracle.database.connection import (
    _NAME,
    _RECORD_FIELD_TABLES,
    _SUBSTRATE_TABLES,
    OracleDestination,
    open_connection,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

CORE_PROTECTED_TABLES = (
    *sorted(_RECORD_FIELD_TABLES),
    "CORE_WRITE_SERIALIZATION",
    "MANAGED_NAMESPACE_HISTORY",
    "MANAGED_MIGRATION_STEPS",
    "CORE_INITIALIZATION_INTENT",
    "CORE_SCHEMA_MIGRATIONS",
    "CORE_STORAGE_IDENTITY",
    "CORE_STORAGE_HISTORY_RECEIPTS",
    "CORE_HISTORY_DELETION_EXCLUSIONS",
    "ORACLE_STORAGE_CHANGES",
    "RELEVANCE_NATIVE_VECTOR_STEPS",
    "RELEVANCE_NATIVE_VECTOR_LAYOUTS",
    "MEMORY_NATIVE_VECTOR_LAYOUTS",
    "MEMORY_NATIVE_VECTOR_STEPS",
    "MEMORY_INITIAL_VECTOR_ORIGINS",
    "MEMORY_INITIAL_VECTOR_LAYOUTS",
    "MEMORY_INITIAL_VECTOR_STEPS",
)
MANAGED_PROTECTED_TABLES = CORE_PROTECTED_TABLES
CORE_READONLY_VIEWS = (
    "RELEVANCE_VECTOR_INDEX_METADATA",
    "MEMORY_VECTOR_INDEX_METADATA",
    "PLUGIN_RECORD_OBJECT_METADATA",
)


def probe_initialization_credentials(operator, runtime):
    """Authenticate the exact preprovisioned users without creating or granting anything."""
    if type(operator) is not OracleDestination or type(runtime) is not OracleDestination:
        raise CoreStorageUnavailable("Oracle setup target is invalid.")
    coordinates = (
        "host",
        "port",
        "service_name",
        "sid",
        "namespace",
        "tls_ca_certificate",
        "local_tcp",
        "tls_root_certificate",
        "tls_root_sha256",
    )
    if (
        operator.user != operator.namespace
        or runtime.user == operator.user
        or any(getattr(operator, name) != getattr(runtime, name) for name in coordinates)
    ):
        raise CoreStorageUnavailable("Oracle setup requires separate exact-target users.")
    with open_connection(operator, namespace_required=False) as connection:
        if rows(connection, "SELECT object_name FROM user_objects FETCH FIRST 1 ROW ONLY"):
            raise CoreStorageUnavailable("Oracle setup requires an empty dedicated owner schema.")
        require_maintenance_privileges(connection, runtime)
    with open_connection(runtime, namespace_required=False) as connection:
        require_runtime_privileges(connection, runtime)


def _identity(connection):
    return row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace FROM dual",
    )


def require_maintenance_privileges(connection, runtime):
    """Inspect the exact owner's schema and native-lock privileges without DDL."""
    actual = _identity(connection)
    if (
        actual["principal"] != runtime.namespace
        or actual["namespace"] != runtime.namespace
        or runtime.user == runtime.namespace
    ):
        raise CoreStorageUnavailable(
            "Oracle maintenance requires the exact dedicated schema owner."
        )
    privileges = {
        item["privilege"] for item in rows(connection, "SELECT privilege FROM session_privs")
    }
    if (
        not {
            "CREATE SESSION",
            "CREATE TABLE",
            "CREATE TRIGGER",
            "CREATE SEQUENCE",
            "CREATE VIEW",
        }
        <= privileges
    ):
        raise CoreStorageUnavailable("Oracle maintenance owner lacks required schema privileges.")
    lock_grant = row(
        connection,
        (
            "SELECT 1 FROM all_tab_privs WHERE table_schema='SYS' AND "
            "table_name='DBMS_LOCK' AND privilege='EXECUTE' AND (grantee=USER OR "
            "grantee='PUBLIC' OR grantee IN (SELECT role FROM session_roles)) FETCH "
            "FIRST 1 ROW ONLY"
        ),
    )
    if lock_grant is None:
        raise CoreStorageUnavailable(
            "Oracle maintenance owner requires its provisioned native lock capability."
        )


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    actual = _identity(connection)
    if (
        actual["principal"] != runtime.namespace
        or actual["namespace"] != runtime.namespace
        or runtime.user == runtime.namespace
        or not _NAME.fullmatch(runtime.user)
    ):
        raise CoreStorageUnavailable("Oracle grants require the exact dedicated schema owner.")
    if connection.transaction_in_progress:
        raise CoreStorageUnavailable("Oracle grants cannot commit an application transaction.")
    present = {
        item["table_name"] for item in rows(connection, "SELECT table_name FROM user_tables")
    }
    if not present >= _SUBSTRATE_TABLES:
        raise CoreStorageUnavailable("Oracle runtime schema is incomplete.")
    protected = set(protected_tables)
    native_tables = set()
    if present - _SUBSTRATE_TABLES - protected:
        from branespace.data_layer.oracle.database.catalog import (
            read_native_objects,
            validate_native_manifest,
        )

        objects, auxiliary_tables = read_native_objects(connection)
        validate_native_manifest(objects, runtime_user=runtime.user)
        native_tables = {obj["table"] for obj in objects if obj["present"]} | auxiliary_tables
        from branespace.data_layer.oracle.extensions.record_recovery import (
            manifest_objects,
            read_record_objects,
        )

        records = read_record_objects(connection)
        native_tables.update(
            obj.name for obj, _, _ in manifest_objects(records) if obj.kind == "table"
        )
    if present - _SUBSTRATE_TABLES - protected - native_tables:
        raise CoreStorageUnavailable("Oracle Core namespace contains an unrecognized table.")
    # Native grants have their own retained intent. A static grant refresh must
    # neither broaden them nor grant access to Oracle's private IVF internals.
    for table in sorted(present - native_tables):
        # Revoke only existing direct grants, then install the exact selected
        # profile. Inherited/public authority is independently rejected below.
        grants = rows(
            connection,
            "SELECT privilege FROM user_tab_privs_made "
            "WHERE grantee=:principal AND table_name=:table_name",
            {"principal": runtime.user, "table_name": table},
        )
        if grants:
            execute(connection, f'REVOKE ALL ON "{table}" FROM "{runtime.user}"')
        privileges = "SELECT"
        if table not in protected:
            privileges = "SELECT, INSERT" if table == "EVENTS" else "SELECT, INSERT, UPDATE, DELETE"
        execute(connection, f'GRANT {privileges} ON "{table}" TO "{runtime.user}"')
    views = {item["view_name"] for item in rows(connection, "SELECT view_name FROM user_views")}
    if views != set(CORE_READONLY_VIEWS):
        raise CoreStorageUnavailable("Oracle Core namespace has an unrecognized view inventory.")
    for view in CORE_READONLY_VIEWS:
        execute(connection, f'GRANT SELECT ON "{view}" TO "{runtime.user}"')


def require_runtime_privileges(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    actual = _identity(connection)
    if (
        actual != {"principal": runtime.user, "namespace": runtime.namespace}
        or runtime.user == runtime.namespace
    ):
        raise CoreStorageUnavailable("Oracle runtime principal differs or owns its schema.")
    if any(
        item["privilege"] != "CREATE SESSION"
        for item in rows(connection, "SELECT privilege FROM session_privs")
    ):
        raise CoreStorageUnavailable("Oracle runtime has system maintenance authority.")
    grants = rows(
        connection,
        "SELECT table_name, type AS object_type, privilege, grantable FROM all_tab_privs "
        "WHERE table_schema=:owner AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles))",
        {"owner": runtime.namespace},
    )
    protected = set(protected_tables) | set(CORE_READONLY_VIEWS)
    # Setup probes an empty owner schema before these journals exist. Ordinary
    # sessions independently require the complete migration and admission chain.
    record_tables = set()
    if (
        row(
            connection,
            "SELECT 1 FROM all_tables WHERE owner=:owner AND table_name='PLUGIN_RECORD_FIELD_OBJECTS'",
            {"owner": runtime.namespace},
        )
        is not None
    ):
        record_tables = {
            value["object_name"]
            for value in rows(
                connection,
                "SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table'",
            )
        }

    for grant in grants:
        # Oracle creates this PUBLIC grant on the USER object. It controls
        # invoker-rights inheritance, not object DDL/DML in the Core schema.
        if grant == {
            "table_name": runtime.namespace,
            "object_type": "USER",
            "privilege": "INHERIT PRIVILEGES",
            "grantable": "NO",
        }:
            continue
        allowed = (
            {"SELECT"}
            if grant["table_name"] in protected
            else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        )
        if grant["table_name"] == "EVENTS" or grant["table_name"] in record_tables:
            allowed = {"SELECT", "INSERT"}
        if grant["privilege"] not in allowed or grant["grantable"] != "NO":
            raise CoreStorageUnavailable("Oracle runtime has native maintenance authority.")
    columns = rows(
        connection,
        "SELECT table_name, privilege FROM all_col_privs "
        "WHERE table_schema=:owner AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles))",
        {"owner": runtime.namespace},
    )
    if any(
        item["table_name"] in protected | record_tables
        or item["privilege"] not in {"INSERT", "UPDATE"}
        for item in columns
    ):
        raise CoreStorageUnavailable("Oracle runtime has protected column authority.")
    lock_grant = row(
        connection,
        "SELECT 1 FROM all_tab_privs WHERE table_schema='SYS' "
        "AND table_name='DBMS_LOCK' AND privilege='EXECUTE' "
        "AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles)) FETCH FIRST 1 ROW ONLY",
    )
    if lock_grant is None:
        raise CoreStorageUnavailable(
            "Oracle runtime requires its provisioned native lock capability."
        )
