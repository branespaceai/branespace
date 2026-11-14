"""Native mutation clock for conservative, short-lived availability observations.

The schema owner installs these guards; runtime grants permit only clock reads.
Every Core table participates, including mutable projections and deletions. This
clock is not canonical truth and cannot authorize replay or settle an outcome.
"""

from hashlib import sha256

from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.oracle.database.statements import execute, row, rows

_GUARD_BODY = (
    "BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; "
    "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, "
    "'Core mutation clock is unavailable'); END IF; END;"
)
# Core upgrades retain their installed spelling. Match each complete program;
# arbitrary whitespace normalization or a prefix cannot attest a guard.
_GUARD_BODIES = frozenset((
    _GUARD_BODY,
    _GUARD_BODY.replace("-20023, '", "-20023,'"),
    "BEGIN\n"
    "    UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1;\n"
    "    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, "
    "'Core mutation clock is unavailable'); END IF;\n"
    "END;",
))


def _trigger(table):
    if table == "TURN_PROJECTION_CHANGES":
        return "TURN_PROJECTION_CHANGE_CLOCK"
    # Migration 0046 already installed these names using lowercase table
    # spellings. Keep that exact identity on upgrades and fresh installations;
    # eligibility still checks the entire program and its exact target table.
    if table in {"EVENT_TYPE_HEADS", "JOB_EVENT_HEADS"}:
        table = table.lower()
    return "ORACLE_CHANGED_" + sha256(table.encode("ascii")).hexdigest()[:12].upper()


def install_change_tracking(connection):
    for statement in change_tracking_statements():
        execute(connection, statement)


def revision_query_parts():
    """Compose the clock only inside an eligible, owned fixed read."""
    return (
        ["committed_change_input AS (SELECT 1 AS singleton FROM dual)"],
        ["SELECT 'committed_change' AS record_role,'1' AS record_key,"
         "CAST(NULL AS NUMBER(10)) AS record_position FROM committed_change_input"],
        ["committed_clock.revision AS committed_change_revision",
         "committed_clock.ORA_ROWSCN AS committed_change_commit_scn",
         "CASE WHEN k.record_role='committed_change' THEN SYS_CONTEXT('USERENV','CURRENT_SCHEMA') "
         "END AS committed_change_namespace"],
        ["LEFT JOIN oracle_storage_changes committed_clock "
         "ON k.record_role='committed_change' AND committed_clock.singleton=1"],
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
        commit_scn = record["committed_change_commit_scn"]
        selector = record["record_role"], record["record_key"], record["record_position"]
    except (KeyError, TypeError):
        raise TransactionScopeError("Committed-change evidence is invalid.") from None
    if (
        selector != ("committed_change", "1", None)
        or type(namespace) is not str or not namespace
        or type(revision) is not int or revision < 0
        or type(commit_scn) is not int or commit_scn < 0
    ):
        raise TransactionScopeError("Committed-change evidence is invalid.")
    return namespace, revision, commit_scn


def revision_witness(connection, transactions):
    """Return the original native witness, or disable retained clock use."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None or not transactions._read_profile_eligible():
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
    """Fresh protected clock and commit SCN in the exact immutable snapshot."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None or not transactions._read_profile_eligible():
        return None
    record = row(
        connection,
        "SELECT revision,ORA_ROWSCN AS commit_scn,"
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace "
        "FROM oracle_storage_changes WHERE singleton=1",
    )
    if (
        record is None
        or any(
            type(record[name]) is not int or record[name] < 0 for name in ("revision", "commit_scn")
        )
        or type(record["namespace"]) is not str
        or not record["namespace"]
        or transactions._observation_witness() is not witness
    ):
        return None
    return record["namespace"], record["revision"], record["commit_scn"]


def change_tracking_statements(*, tables=_SUBSTRATE_TABLES):
    """Return the exact adapter-owned guards for installation and manifest hashing."""
    statements = []
    for table in sorted(tables - {"ORACLE_STORAGE_CHANGES"}):
        statements.append(
            f"CREATE TRIGGER {_trigger(table)} BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            + _GUARD_BODY,
        )
    return tuple(statements)


def change_tracking_eligible(connection):
    identity = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace FROM dual",
    )
    if identity["principal"] == identity["namespace"]:
        return False
    if any(
        record["privilege"] != "CREATE SESSION"
        for record in rows(connection, "SELECT privilege FROM session_privs")
    ):
        return False
    # Include public and enabled-role grants, including column-level authority.
    grants = rows(
        connection,
        "SELECT privilege FROM all_tab_privs WHERE table_schema=:owner "
        "AND table_name='ORACLE_STORAGE_CHANGES' AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles)) "
        "UNION SELECT privilege FROM all_col_privs WHERE table_schema=:owner "
        "AND table_name='ORACLE_STORAGE_CHANGES' AND (grantee=USER OR grantee='PUBLIC' "
        "OR grantee IN (SELECT role FROM session_roles))",
        {"owner": identity["namespace"]},
    )
    if any(record["privilege"] != "SELECT" for record in grants):
        return False
    # ALL_OBJECTS hides another user's trigger objects from this restricted
    # runtime. ALL_TRIGGERS exposes guards on its accessible tables. Match the
    # complete installed definition and enabled state, not merely its name.
    # An invalid enabled trigger recompiles or blocks DML; it cannot silently
    # let a write bypass the guard. No catalog-wide privileges are needed.
    present = {
        record["trigger_name"]: record["table_name"]
        for record in rows(
            connection,
            "SELECT trigger_name,table_name,trigger_body FROM all_triggers "
            "WHERE owner=:owner AND table_owner=:owner AND status='ENABLED' "
            "AND trigger_type='BEFORE STATEMENT' AND base_object_type='TABLE' "
            "AND triggering_event='INSERT OR UPDATE OR DELETE' AND when_clause IS NULL "
            "AND RTRIM(action_type)='PL/SQL'",
            {"owner": identity["namespace"]},
        )
        if record["trigger_body"] in _GUARD_BODIES
    }
    return all(
        present.get(_trigger(table)) == table
        for table in _SUBSTRATE_TABLES - {"ORACLE_STORAGE_CHANGES"}
    )
