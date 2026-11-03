"""Protected committed revisions and exact generated-table instrumentation."""

from psycopg import sql

from branespace.kernel.ports.substrate.transactions import TransactionScopeError

CLOCK_TABLE = "postgresql_storage_changes"
TRIGGER_NAME = "core_storage_changed"
FUNCTION_NAME = "maintain_storage_change_revision"
MAX_REVISION = 2**63 - 1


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
        ["c.revision AS committed_change_revision"],
        [f"LEFT JOIN {CLOCK_TABLE} c ON k.record_role='committed_change' AND c.singleton=1"],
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
