"""Protected committed revisions and exact generated-table instrumentation."""

from psycopg import sql

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

CLOCK_TABLE = "postgresql_storage_changes"
TRIGGER_NAME = "core_storage_changed"
FUNCTION_NAME = "maintain_storage_change_revision"
MAX_REVISION = 2**63 - 1


def require_physical_mutation_profile(connection, destination):
    """Verify clock structure only when a selected physical transport opens."""
    from branespace.data_layer.common.transactions.schema_current.maintenance import _head
    from branespace.data_layer.postgresql.database.migrations import load_migrations
    from branespace.data_layer.postgresql.runtime.privileges import (
        CORE_PROTECTED_TABLES,
        require_runtime_privileges,
    )

    head = _head(connection, "postgresql")
    if head["complete"] != 1:
        raise CoreStorageUnavailable("PostgreSQL schema preparation is incomplete.")
    source = next(item.source for item in load_migrations() if item.version == "0032")
    body = source.split("$clock$")[1].strip()
    records = connection.execute(
        "SELECT c.relname AS table_name,t.tgname,t.tgtype,t.tgenabled,t.tgnargs,t.tgargs,t.tgqual,"
        "p.proname,p.pronargs,p.prorettype='pg_catalog.trigger'::regtype AS trigger_function,"
        "p.prosecdef,p.proconfig,p.prosrc,l.lanname,n.oid=c.relnamespace AS same_namespace "
        "FROM pg_class c JOIN pg_namespace selected ON selected.oid=c.relnamespace "
        "LEFT JOIN pg_trigger t ON t.tgrelid=c.oid AND NOT t.tgisinternal "
        "LEFT JOIN pg_proc p ON p.oid=t.tgfoid LEFT JOIN pg_namespace n ON n.oid=p.pronamespace "
        "LEFT JOIN pg_language l ON l.oid=p.prolang "
        "WHERE selected.nspname=current_schema() AND c.relkind IN ('r','p') AND c.relname<>%s",
        (CLOCK_TABLE,),
    ).fetchall()
    # Operator lifecycle tables use their own exclusion/phase protocol. They
    # must be protected from runtime writes but are not part of the data clock.
    managed = {"managed_namespace_history", "managed_migration_steps"}
    all_tables = {item["table_name"] for item in records}
    require_runtime_privileges(
        connection,
        destination,
        protected_tables=(*CORE_PROTECTED_TABLES, *sorted(all_tables & managed)),
    )
    tables, verified = all_tables - managed, set()
    for item in records:
        if item["table_name"] in managed:
            continue
        if item["proname"] != FUNCTION_NAME:
            continue
        record = dict(item)
        table = record.pop("table_name")
        trigger = record.pop("tgname")
        if type(record["prosrc"]) is str:
            record["prosrc"] = record["prosrc"].strip()
        if (
            table in verified
            or trigger not in (TRIGGER_NAME, table + "_c")
            or record
            != {
                "tgtype": 30,
                "tgenabled": "O",
                "tgnargs": 0,
                "tgargs": b"",
                "tgqual": None,
                "proname": FUNCTION_NAME,
                "pronargs": 0,
                "trigger_function": True,
                "prosecdef": True,
                "proconfig": ["search_path=pg_catalog"],
                "prosrc": body,
                "lanname": "plpgsql",
                "same_namespace": True,
            }
        ):
            raise TransactionScopeError("PostgreSQL committed-change trigger profile differs.")
        verified.add(table)
    if not tables or tables != verified:
        raise TransactionScopeError("PostgreSQL committed-change trigger coverage is incomplete.")
    return head["revision"]


def trigger_sql(table):
    return sql.SQL(
        "CREATE TRIGGER {} BEFORE INSERT OR UPDATE OR DELETE ON {} "
        "FOR EACH STATEMENT EXECUTE FUNCTION {}()"
    ).format(sql.Identifier(TRIGGER_NAME), sql.Identifier(table), sql.Identifier(FUNCTION_NAME))


def tracked_create_sql(table, create_statement):
    """One atomic PostgreSQL statement creates a table and its clock trigger.

    Existing native provisioning records one table intent. A single DO statement
    preserves its all-or-nothing DDL/unknown-acknowledgement contract, without a
    new independently replayable preparation step.
    """
    return sql.SQL("DO $tracked_table$ BEGIN EXECUTE {}; EXECUTE {}; END $tracked_table$").format(
        sql.Literal(create_statement.as_string()), sql.Literal(trigger_sql(table).as_string())
    )


def require_table_trigger(connection, *, relation_oid):
    """Exact native-layout proof; called during existing operator inspection."""
    rows = connection.execute(
        "SELECT t.tgname,t.tgtype,t.tgenabled,t.tgnargs,t.tgargs,t.tgqual,"
        "p.proname,p.pronargs,p.prorettype='pg_catalog.trigger'::regtype AS trigger_function,"
        "p.prosecdef,p.proconfig,n.oid=c.relnamespace AS same_namespace "
        "FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid "
        "JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_class c ON c.oid=t.tgrelid "
        "WHERE t.tgrelid=%s AND NOT t.tgisinternal",
        (relation_oid,),
    ).fetchall()
    expected = {
        "tgname": TRIGGER_NAME,
        "tgtype": 30,
        "tgenabled": "O",
        "tgnargs": 0,
        "tgargs": b"",
        "tgqual": None,
        "proname": FUNCTION_NAME,
        "pronargs": 0,
        "trigger_function": True,
        "prosecdef": True,
        "proconfig": ["search_path=pg_catalog"],
        "same_namespace": True,
    }
    if len(rows) != 1 or dict(rows[0]) != expected:
        raise TransactionScopeError("Native table committed-change trigger differs.")


def revision_query_parts():
    return (
        ["committed_change_input AS (SELECT 1 AS singleton)"],
        [
            "SELECT 'committed_change'::text AS record_role,'1'::text AS record_key,"
            "NULL::integer AS record_position FROM committed_change_input"
        ],
        ["committed_clock.revision AS committed_change_revision"],
        [
            f"LEFT JOIN {CLOCK_TABLE} committed_clock "
            "ON k.record_role='committed_change' AND committed_clock.singleton=1"
        ],
        {},
    )


def decode_revision(records):
    rows = tuple(records)
    if len(rows) != 1:
        raise TransactionScopeError("Committed-change evidence is missing or ambiguous.")
    row = rows[0]
    revision = row["committed_change_revision"]
    if (
        row["record_role"] != "committed_change"
        or row["record_key"] != "1"
        or row["record_position"] is not None
        or type(revision) is not int
        or not 0 <= revision <= MAX_REVISION
    ):
        raise TransactionScopeError("Committed-change evidence is invalid.")
    return revision


def readonly_revision(connection, transactions):
    """Compatibility path; new closed acquisitions compose the query part."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None:
        return None
    row = connection.execute(
        f"SELECT revision,current_schema() AS namespace FROM {CLOCK_TABLE} WHERE singleton=1"
    ).fetchone()
    if row is None or transactions._observation_witness() is not witness:
        return None
    revision, namespace = row["revision"], row["namespace"]
    if type(revision) is not int or not 0 <= revision <= MAX_REVISION or type(namespace) is not str:
        return None
    return namespace, revision
