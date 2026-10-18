"""Native grants and admission for a runtime role without maintenance authority."""

from psycopg import sql

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

CORE_PROTECTED_TABLES = (
    "core_storage_identity",
    "core_schema_migrations",
    "core_storage_history_receipts",
    "core_history_deletion_exclusions",
    "relevance_native_vector_layouts",
    "relevance_native_vector_steps",
    "memory_native_vector_layouts",
    "memory_native_vector_steps",
    "memory_initial_vector_origins",
    "memory_initial_vector_layouts",
    "memory_initial_vector_steps",
    "plugin_record_field_layouts",
    "plugin_record_field_objects",
    "plugin_record_schema_preparations",
    "plugin_record_preparation_layouts",
)


def require_maintenance_privileges(connection, runtime):
    """Observe effective schema/object ownership; membership alone cannot run DDL."""
    facts = connection.execute(
        "SELECT current_user <> %s AS separate, "
        "has_schema_privilege(current_user,%s,'USAGE') AND "
        "has_schema_privilege(current_user,%s,'CREATE') AS usable, "
        "EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname=%s "
        "AND pg_has_role(current_user,n.nspowner,'USAGE')) AS schema_owner, "
        "NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f','S') "
        "AND NOT pg_has_role(current_user,c.relowner,'USAGE')) AS object_owner, "
        "NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname=%s AND NOT pg_has_role(current_user,p.proowner,'USAGE')) AS routine_owner",
        (runtime.user, *(runtime.namespace for _ in range(5))),
    ).fetchone()
    if facts is None or not all(facts.values()):
        raise CoreStorageUnavailable(
            "PostgreSQL maintenance requires effective ownership of its dedicated schema."
        )


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    role, namespace = sql.Identifier(runtime.user), sql.Identifier(runtime.namespace)
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(namespace, role))
    # Online native layouts own narrower, journaled grants. Routine schema
    # maintenance must neither widen them nor grant an unfinished layout early.
    tables = connection.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f') ORDER BY c.relname",
        (runtime.namespace,),
    ).fetchall()
    record_tables = {
        row["object_name"]
        for row in connection.execute(
            "SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table'"
        ).fetchall()
    }
    names = [
        sql.Identifier(item["relname"])
        for item in tables
        if not item["relname"].startswith(("bnv_", "bmv_", "bmo_"))
        and item["relname"] not in record_tables
    ]
    if names:
        connection.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO {}").format(
                sql.SQL(",").join(names),
                role,
            )
        )
    for table in protected_tables:
        connection.execute(
            sql.SQL("REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {} FROM {}").format(
                sql.Identifier(table), role
            )
        )


def require_runtime_privileges(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    row = connection.execute(
        "SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb "
        "OR has_schema_privilege(current_user, %s, 'CREATE') "
        "OR EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = %s "
        "AND pg_has_role(current_user, n.nspowner, 'MEMBER')) "
        "OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND (pg_has_role(current_user, c.relowner, 'MEMBER') "
        "OR CASE WHEN c.relkind IN ('r', 'p') THEN "
        "has_table_privilege(current_user, c.oid, 'TRIGGER, MAINTAIN, TRUNCATE') ELSE false END)) AS unsafe "
        "FROM pg_roles r WHERE r.rolname = current_user",
        (runtime.namespace, runtime.namespace, runtime.namespace),
    ).fetchone()
    if row is None or row["unsafe"]:
        raise CoreStorageUnavailable("PostgreSQL runtime role has maintenance authority.")
    for table in protected_tables:
        if connection.execute(
            "SELECT has_table_privilege(current_user, %s, 'INSERT, UPDATE, DELETE, TRUNCATE') AS unsafe",
            (table,),
        ).fetchone()["unsafe"]:
            raise CoreStorageUnavailable("PostgreSQL runtime role has maintenance authority.")
