"""Explicit Oracle object grants; the runtime principal cannot own or migrate Core."""

from branespace.data_layer.oracle.database.connection import (
    _NAME,
    _RECORD_FIELD_TABLES,
    _SUBSTRATE_TABLES,
    OracleCleanupReceipt,
    OracleDestination,
    open_connection,
    require_server_version,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

CORE_PROTECTED_TABLES = (
    "MESSAGE_EMBEDDING_SPACES",
    "MESSAGE_EMBEDDING_SLOT_UPGRADES",
    "NOTIFICATION_PROJECTION_STATE",
    "SCHEDULED_CURRENT_EVENTS",
    "CONVERSATION_INTAKE_HEADS",
    "CONVERSATION_TURN_HEADS",
    "WORKER_WAKE_STATE",
    "TURN_PROJECTION_CHANGES",
    "INPUT_PROJECTION_CHANGES",
    "EVENT_TYPE_HEADS",
    "JOB_EVENT_HEADS",
    "AGENT_RELATION_TARGETS",
    "AGENT_JOB_INVOCATIONS",
    "LOCAL_IDENTITY_FACT_STATE",
    "SCOPED_GRANT_FACT_STATE",
    "SCOPED_GRANT_INVALID_STATE",
    "SETTINGS_FACT_STATE",
    "CONVERSATION_RELEVANCE_STATE",
    "OAUTH_CEREMONY_PROJECTION_STATE",
    "OAUTH_RESOURCE_USE_PROJECTION_STATE",
    "ROUTING_PROFILE_PROJECTION_STATE",
    "CORE_SCHEMA_CURRENT",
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
    "RELEVANCE_NATIVE_VECTOR_SLOTS",
    "RELEVANCE_NATIVE_VECTOR_BINDINGS",
    "RELEVANCE_NATIVE_BINDING_RETIREMENTS",
    "MEMORY_NATIVE_VECTOR_LAYOUTS",
    "MEMORY_NATIVE_VECTOR_STEPS",
    "MEMORY_INITIAL_VECTOR_ORIGINS",
    "MEMORY_INITIAL_VECTOR_LAYOUTS",
    "MEMORY_INITIAL_VECTOR_STEPS",
)
MANAGED_PROTECTED_TABLES = CORE_PROTECTED_TABLES
CORE_READONLY_VIEWS = (
    "MESSAGE_EMBEDDING_INDEXES",
    "RELEVANCE_VECTOR_MEMBERS",
    "RELEVANCE_MESSAGE_VECTORS",
    "RELEVANCE_RECORD_VECTORS",
    "RELEVANCE_MESSAGE_LEXICAL_TERMS",
    "RELEVANCE_RECORD_LEXICAL_TERMS",
    "RELEVANCE_VECTOR_INDEX_METADATA",
    "MEMORY_VECTOR_INDEX_METADATA",
    "PLUGIN_RECORD_OBJECT_METADATA",
)
CORE_FACT_ROUTINES = frozenset(
    {
        ("SCOPED_FACT_COORDINATE", "FUNCTION"),
        ("SCOPED_FACT_TOUCH", "PROCEDURE"),
        ("PROJECTION_SOURCE_COORDINATE", "FUNCTION"),
        ("CONTEXT_OPERATION_COORDINATE", "FUNCTION"),
        ("INTAKE_RECORD_KEY", "FUNCTION"),
        ("INTAKE_HEAD_EVENT", "PROCEDURE"),
    }
)


def fact_routine_inventory(tables, columns):
    """Exact routines introduced by the represented forward schema slices."""
    expected = set()
    if any(item["table_name"] == "CONVERSATION_INTAKE_HEADS" for item in tables):
        expected.update({("INTAKE_RECORD_KEY", "FUNCTION"), ("INTAKE_HEAD_EVENT", "PROCEDURE")})
    if any(item["table_name"] == "SCOPED_GRANT_FACT_STATE" for item in tables):
        expected.update(
            {("SCOPED_FACT_COORDINATE", "FUNCTION"), ("SCOPED_FACT_TOUCH", "PROCEDURE")}
        )
    if any(
        item["table_name"] == "RELEVANCE_HOST_PROJECTION_COORDINATION"
        and item["column_name"] == "SOURCE_COORDINATE_KEY"
        for item in columns
    ):
        expected.add(("PROJECTION_SOURCE_COORDINATE", "FUNCTION"))
    if any(
        item["table_name"] == "EVENTS" and item["column_name"] == "CONTEXT_OPERATION_KEY"
        for item in columns
    ):
        expected.add(("CONTEXT_OPERATION_COORDINATE", "FUNCTION"))
    return frozenset(expected)


def probe_initialization_credentials(operator, runtime, *, inspect_native_index=False):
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
    native_index = None
    operator_cleanup = OracleCleanupReceipt() if inspect_native_index else None
    with open_connection(
        operator, namespace_required=False, cleanup_receipt=operator_cleanup
    ) as connection:
        require_server_version(connection)
        if rows(connection, "SELECT object_name FROM user_objects FETCH FIRST 1 ROW ONLY"):
            raise StorageSetupProbeFailure("namespace_not_empty")
        require_maintenance_privileges(connection, runtime)
        if inspect_native_index:
            from branespace.data_layer.oracle.models.native_vector_indexes import (
                hnsw_resource_configuration_ready,
            )
            from branespace.data_layer.oracle.models.native_vector_layout import (
                admitted_index_version,
            )
            from branespace.kernel.ports.infrastructure.core_storage import (
                StorageSetupNativeIndexFact,
            )
            from branespace.kernel.ports.relevance.native_vector_layouts import (
                NativeVectorLayoutPreconditionUnavailable,
            )

            if admitted_index_version(connection.version):
                try:
                    ready = hnsw_resource_configuration_ready(connection)
                except NativeVectorLayoutPreconditionUnavailable:
                    native_index = StorageSetupNativeIndexFact("unavailable")
                else:
                    native_index = StorageSetupNativeIndexFact(
                        "ready" if ready else "configuration_required"
                    )
    if operator_cleanup is not None and operator_cleanup.confirmed is not True:
        raise CoreStorageUnavailable("Oracle setup connection cleanup is unconfirmed.")
    runtime_cleanup = OracleCleanupReceipt() if inspect_native_index else None
    with open_connection(
        runtime, namespace_required=False, cleanup_receipt=runtime_cleanup
    ) as connection:
        require_server_version(connection)
        require_runtime_privileges(connection, runtime)
    if runtime_cleanup is not None and runtime_cleanup.confirmed is not True:
        raise CoreStorageUnavailable("Oracle setup connection cleanup is unconfirmed.")
    return native_index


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
            "CREATE PROCEDURE",
        }
        <= privileges
    ):
        raise StorageSetupProbeFailure("operator_permissions_required")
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
        raise StorageSetupProbeFailure("operator_permissions_required")
    # The definer-owned full-CLOB index hash needs a direct package grant;
    # roles do not confer authority inside stored definer-rights code.
    if (
        row(
            connection,
            "SELECT 1 FROM all_tab_privs WHERE table_schema='SYS' AND "
            "table_name='DBMS_CRYPTO' AND privilege='EXECUTE' AND grantee=USER",
        )
        is None
    ):
        raise StorageSetupProbeFailure("operator_permissions_required")


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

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
    change = begin_profile_change(connection, "oracle")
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
        if table in {"OAUTH_RESOURCE_USE_GLOBAL", "ROUTING_PROFILE_GLOBAL"}:
            privileges = "SELECT, UPDATE"
        execute(connection, f'GRANT {privileges} ON "{table}" TO "{runtime.user}"')
    views = {item["view_name"] for item in rows(connection, "SELECT view_name FROM user_views")}
    if views != set(CORE_READONLY_VIEWS):
        raise CoreStorageUnavailable("Oracle Core namespace has an unrecognized view inventory.")
    for view in CORE_READONLY_VIEWS:
        execute(connection, f'GRANT SELECT ON "{view}" TO "{runtime.user}"')
    for function in (
        "SCOPED_FACT_COORDINATE",
        "PROJECTION_SOURCE_COORDINATE",
        "CONTEXT_OPERATION_COORDINATE",
    ):
        execute(connection, f'GRANT EXECUTE ON {function} TO "{runtime.user}"')
    with open_connection(runtime) as check:
        require_runtime_privileges(check, runtime, protected_tables=protected_tables)
    transactions = OracleUnitOfWork(connection)
    with transactions.transaction() as scope:
        complete_profile_change(
            connection, "oracle", change, transactions=transactions, scope=scope
        )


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
        raise StorageSetupProbeFailure("runtime_permissions_excessive")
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
        if grant["table_name"] in {"OAUTH_RESOURCE_USE_GLOBAL", "ROUTING_PROFILE_GLOBAL"}:
            allowed = {"SELECT", "UPDATE"}
        if (
            grant["table_name"]
            in {
                "SCOPED_FACT_COORDINATE",
                "PROJECTION_SOURCE_COORDINATE",
                "CONTEXT_OPERATION_COORDINATE",
            }
            and grant["object_type"] == "FUNCTION"
        ):
            allowed = {"EXECUTE"}
        if grant["privilege"] not in allowed or grant["grantable"] != "NO":
            raise StorageSetupProbeFailure("runtime_permissions_excessive")
    columns = rows(
        connection,
        "SELECT table_name, privilege FROM all_col_privs "
        "WHERE table_schema=:owner AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles))",
        {"owner": runtime.namespace},
    )
    if any(
        item["table_name"] in protected | record_tables
        or item["table_name"] in {"OAUTH_RESOURCE_USE_GLOBAL", "ROUTING_PROFILE_GLOBAL"}
        and item["privilege"] != "UPDATE"
        or item["privilege"] not in {"INSERT", "UPDATE"}
        for item in columns
    ):
        raise StorageSetupProbeFailure("runtime_permissions_excessive")
    lock_grant = row(
        connection,
        "SELECT 1 FROM all_tab_privs WHERE table_schema='SYS' "
        "AND table_name='DBMS_LOCK' AND privilege='EXECUTE' "
        "AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles)) FETCH FIRST 1 ROW ONLY",
    )
    if lock_grant is None:
        raise StorageSetupProbeFailure("runtime_permissions_required")
    if (
        row(
            connection,
            "SELECT 1 FROM all_tab_privs WHERE table_schema='SYS' AND "
            "table_name='DBMS_CRYPTO' AND privilege='EXECUTE' AND "
            "(grantee=USER OR grantee='PUBLIC' OR grantee IN (SELECT role FROM session_roles)) "
            "FETCH FIRST 1 ROW ONLY",
        )
        is not None
    ):
        raise StorageSetupProbeFailure("runtime_permissions_excessive")
