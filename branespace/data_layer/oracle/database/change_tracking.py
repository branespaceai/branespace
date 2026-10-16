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


def _trigger(table):
    return "ORACLE_CHANGED_" + sha256(table.encode("ascii")).hexdigest()[:12].upper()


def install_change_tracking(connection):
    for statement in change_tracking_statements():
        execute(connection, statement)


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
        if record["trigger_body"] == _GUARD_BODY
    }
    return all(
        present.get(_trigger(table)) == table
        for table in _SUBSTRATE_TABLES - {"ORACLE_STORAGE_CHANGES"}
    )
