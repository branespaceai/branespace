"""Native grants and admission for a runtime role without maintenance authority."""

from psycopg import sql

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

CORE_PROTECTED_TABLES = (
    "postgresql_storage_changes",
    "conversation_intake_heads",
    "conversation_turn_heads",
    "worker_wake_state",
    "turn_projection_changes",
    "input_projection_changes",
    "event_type_heads",
    "job_event_heads",
    "agent_relation_targets",
    "agent_job_invocations",
    "notification_projection_state",
    "relevance_vector_members",
    "relevance_message_vectors",
    "relevance_record_vectors",
    "relevance_message_lexical_terms",
    "relevance_record_lexical_terms",
    "scheduled_current_events",
    "settings_fact_state",
    "local_identity_fact_state",
    "scoped_grant_fact_state",
    "scoped_grant_invalid_state",
    "conversation_relevance_state",
    "oauth_ceremony_projection_state",
    "oauth_resource_use_projection_state",
    "routing_profile_projection_state",
    "core_schema_current",
    "core_storage_identity",
    "core_schema_migrations",
    "core_storage_history_receipts",
    "core_history_deletion_exclusions",
    "relevance_native_vector_layouts",
    "relevance_native_vector_steps",
    "relevance_native_vector_slots",
    "relevance_native_binding_retirements",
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
    """Provision under caller-owned exclusion; publish only verified committed grants.

    PostgreSQL grants are transactional, but the independent runtime principal
    can inspect them only after commit. Keep the profile non-ready through that
    interval and after any failed or uncertain dispatch. Never commit a caller's
    active application or history writer.
    """
    from psycopg.pq import TransactionStatus

    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.postgresql.database.connection import open_connection
    from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise CoreStorageUnavailable("PostgreSQL grants require an idle maintenance connection.")
    require_maintenance_privileges(connection, runtime)
    change = begin_profile_change(connection, "postgresql")
    with connection.transaction():
        _grant_runtime_access(connection, runtime, protected_tables=protected_tables)
    with open_connection(runtime, readonly=True) as check:
        require_runtime_privileges(check, runtime, protected_tables=protected_tables)
    transactions = PostgreSQLUnitOfWork(connection)
    with transactions.transaction() as scope:
        complete_profile_change(
            connection, "postgresql", change, transactions=transactions, scope=scope
        )


def _grant_runtime_access(connection, runtime, *, protected_tables):
    role, namespace = sql.Identifier(runtime.user), sql.Identifier(runtime.namespace)
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(namespace, role))
    for table, routine in (
        ("postgresql_storage_changes", "maintain_storage_change_revision"),
        ("conversation_intake_heads", "maintain_current_intake_head"),
        ("conversation_turn_heads", "maintain_turn_work_head"),
        ("worker_wake_state", "maintain_worker_wake_head"),
        ("turn_projection_changes", "maintain_turn_projection_change"),
        ("input_projection_changes", "maintain_input_projection_change"),
        ("event_type_heads", "maintain_corpus_event_head"),
        ("job_event_heads", "maintain_corpus_job_head"),
        ("agent_relation_targets", "maintain_agent_relation_targets"),
        ("agent_job_invocations", "maintain_agent_job_invocations"),
        ("notification_projection_state", "maintain_notification_projection_state"),
        ("conversation_relevance_state", "maintain_message_source_state"),
        ("settings_fact_state", "maintain_settings_fact_revision"),
        ("scheduled_current_events", "maintain_scheduled_current_event"),
        ("local_identity_fact_state", "maintain_identity_fact_revision"),
        ("scoped_grant_fact_state", "maintain_scoped_grant_fact_revision"),
    ):
        if table in protected_tables:
            # Native restore omits ACLs. Re-establish trigger-only invocation
            # instead of admitting a restored PUBLIC EXECUTE default.
            connection.execute(
                sql.SQL("REVOKE ALL ON FUNCTION {}() FROM PUBLIC, {}").format(
                    sql.Identifier(runtime.namespace, routine), role
                )
            )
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
    for table in ("oauth_resource_use_global", "routing_profile_global"):
        connection.execute(
            sql.SQL("REVOKE INSERT, DELETE, TRUNCATE ON {} FROM {}").format(
                sql.Identifier(table), role
            )
        )


def require_runtime_privileges(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    row = connection.execute(
        "SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb "
        "OR has_schema_privilege(current_user, %s, 'CREATE') "
        "OR EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = %s "
        "AND pg_has_role(current_user, n.nspowner, 'MEMBER')) "
        "OR 15<>(SELECT COUNT(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname=%s AND p.proname IN ('maintain_message_source_state',"
        "'maintain_identity_fact_revision','maintain_scoped_grant_fact_revision',"
        "'maintain_settings_fact_revision','maintain_scheduled_current_event',"
        "'maintain_notification_projection_state','maintain_current_intake_head',"
        "'maintain_turn_work_head','maintain_worker_wake_head',"
        "'maintain_turn_projection_change',"
        "'maintain_corpus_event_head','maintain_corpus_job_head','maintain_agent_relation_targets','maintain_agent_job_invocations',"
        "'maintain_storage_change_revision') AND p.pronargs=0 "
        "AND p.prokind='f' AND p.prorettype='pg_catalog.trigger'::regtype AND p.prosecdef "
        "AND p.proconfig=ARRAY['search_path=pg_catalog'] "
        "AND NOT has_function_privilege(current_user,p.oid,'EXECUTE')) "
        "OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND (pg_has_role(current_user, c.relowner, 'MEMBER') "
        "OR CASE WHEN c.relkind IN ('r', 'p') THEN "
        "has_table_privilege(current_user, c.oid, 'TRIGGER, MAINTAIN, TRUNCATE') ELSE false END)) AS unsafe "
        "FROM pg_roles r WHERE r.rolname = current_user",
        (runtime.namespace,) * 4,
    ).fetchone()
    if row is None or row["unsafe"]:
        raise CoreStorageUnavailable("PostgreSQL runtime role has maintenance authority.")
    for table in protected_tables:
        if connection.execute(
            "SELECT has_table_privilege(current_user, %s, 'INSERT, UPDATE, DELETE, TRUNCATE') "
            "OR has_any_column_privilege(current_user, %s, 'INSERT, UPDATE') AS unsafe",
            (table, table),
        ).fetchone()["unsafe"]:
            raise CoreStorageUnavailable("PostgreSQL runtime role has maintenance authority.")
    for table in ("oauth_resource_use_global", "routing_profile_global"):
        if connection.execute(
            "SELECT has_table_privilege(current_user, %s, 'INSERT, DELETE, TRUNCATE') "
            "OR has_any_column_privilege(current_user, %s, 'INSERT') AS unsafe",
            (table, table),
        ).fetchone()["unsafe"]:
            raise CoreStorageUnavailable("PostgreSQL runtime role has maintenance authority.")
