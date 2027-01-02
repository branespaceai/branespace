"""Native mutation clock for conservative, short-lived availability observations.

The schema owner installs these guards; runtime grants permit only clock reads.
Every Core table participates, including mutable projections and deletions. This
clock is not canonical truth and cannot authorize replay or settle an outcome.
"""

import json
from hashlib import sha256
from threading import get_ident

from oracledb import DatabaseError

from branespace.data_layer.oracle.database.connection import (
    _SUBSTRATE_TABLES,
    _require_namespace,
    _table_presence,
    _verify_namespace,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows

_GUARD_BODY = (
    "BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; "
    "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, "
    "'Core mutation clock is unavailable'); END IF; END;"
)
# Core upgrades retain their installed spelling. Match each complete program;
# arbitrary whitespace normalization or a prefix cannot attest a guard.
_GUARD_BODIES = frozenset(
    (
        _GUARD_BODY,
        _GUARD_BODY.replace("-20023, '", "-20023,'"),
        "BEGIN\n"
        "    UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1;\n"
        "    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, "
        "'Core mutation clock is unavailable'); END IF;\n"
        "END;",
    )
)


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
        [
            "SELECT 'committed_change' AS record_role,'1' AS record_key,"
            "CAST(NULL AS NUMBER(10)) AS record_position FROM committed_change_input"
        ],
        [
            "committed_clock.revision AS committed_change_revision",
            "committed_clock.ORA_ROWSCN AS committed_change_commit_scn",
            "CASE WHEN k.record_role='committed_change' THEN SYS_CONTEXT('USERENV','CURRENT_SCHEMA') "
            "END AS committed_change_namespace",
        ],
        [
            "LEFT JOIN oracle_storage_changes committed_clock "
            "ON k.record_role='committed_change' AND committed_clock.singleton=1"
        ],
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
    except KeyError, TypeError:
        raise TransactionScopeError("Committed-change evidence is invalid.") from None
    if (
        selector != ("committed_change", "1", None)
        or type(namespace) is not str
        or not namespace
        or type(revision) is not int
        or revision < 0
        or type(commit_scn) is not int
        or commit_scn < 0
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


_CLOCK_PRIVILEGES = (
    "CASE WHEN "
    "SYS_CONTEXT('USERENV','SESSION_USER')=SYS_CONTEXT('USERENV','CURRENT_SCHEMA') OR "
    "EXISTS (SELECT 1 FROM session_privs WHERE privilege <> 'CREATE SESSION') OR "
    "EXISTS (SELECT 1 FROM (SELECT table_schema,table_name,grantee,privilege FROM all_tab_privs "
    "UNION ALL SELECT table_schema,table_name,grantee,privilege FROM all_col_privs) grants "
    "WHERE table_schema=SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AND table_name='ORACLE_STORAGE_CHANGES' "
    "AND privilege <> 'SELECT' AND (grantee=USER OR grantee='PUBLIC' OR grantee IN "
    "(SELECT role FROM session_roles))) THEN 0 ELSE 1 END"
)


def _guards_present(connection, namespace):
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
            {"owner": namespace},
        )
        # Match the recovery catalog. Data Pump appends line endings after
        # the complete program. Preserve every other character.
        if type(record["trigger_body"]) is str
        and record["trigger_body"].rstrip("\r\n") in _GUARD_BODIES
    }
    return all(
        present.get(_trigger(table)) == table
        for table in _SUBSTRATE_TABLES - {"ORACLE_STORAGE_CHANGES"}
    )


def change_tracking_eligible(connection):
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

    if type(connection) is LeaseConnection:
        owner = getattr(connection._lease._owner, "_structural_profile_owner", None)
        if type(owner) is OracleConnectionOwner and owner._lifecycle_profile:
            return owner._physical_profile(connection) is True
    identity = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace,"
        + _CLOCK_PRIVILEGES
        + " AS eligible FROM dual",
    )
    return identity["eligible"] == 1 and _guards_present(connection, identity["namespace"])


def physical_runtime_profile(connection, destination, revision, history):
    """Acquire namespace, grants, schema head and canonical admission in one cut."""
    from branespace.data_layer.common.transactions.schema_current import COLUMNS, installed_schema
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        _head,
        decode_head,
    )
    from branespace.data_layer.oracle.runtime.history import (
        acquire_current_admission_records,
        decode_current_admission_records,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    presence, parameters = _table_presence(_SUBSTRATE_TABLES, destination.namespace)
    part = (
        (),
        ("SELECT 'physical_profile','1',0 FROM dual",),
        (
            "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS physical_namespace",
            "SYS_CONTEXT('USERENV','SESSION_USER') AS physical_principal",
            "SYS_CONTEXT('USERENV','PROXY_USER') AS physical_proxy",
            presence + " AS physical_table_count",
            "(SELECT COUNT(*) FROM (SELECT singleton FROM core_schema_current FETCH FIRST 2 ROWS ONLY))"
            " AS physical_head_count",
            _CLOCK_PRIVILEGES + " AS physical_clock_eligibility",
        ),
        (),
        parameters,
    )
    try:
        records = acquire_current_admission_records(
            read=lambda sql, binds: rows(connection, sql, binds),
            expected_history=history,
            parts=(part,),
            maximum_rows=66,
        )
    except DatabaseError, CoreStorageUnavailable:
        # An incomplete upgrade can have an unreadable canonical projection.
        # Preserve its ordinary incomplete profile only after validating the
        # original namespace/table roster and the complete standalone header.
        _verify_namespace(connection, destination, required_tables=_SUBSTRATE_TABLES)
        head = _head(connection, "oracle")
        if head["complete"]:
            raise
        return False, head["revision"]
    profiles = [rec for rec in records if rec["record_role"] == "physical_profile"]
    if len(profiles) != 1 or (profiles[0]["record_key"], profiles[0]["record_position"]) != (
        "1",
        0,
    ):
        raise CoreStorageUnavailable("Oracle physical profile is missing or ambiguous.")
    profile = profiles[0]
    if destination.proxy_user and (profile["physical_principal"], profile["physical_proxy"]) != (
        destination.user,
        destination.proxy_user,
    ):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        raise ConversationStorageError("Oracle recovery proxy identity differs.")
    _require_namespace(
        destination.namespace,
        profile["physical_namespace"],
        len(_SUBSTRATE_TABLES),
        profile["physical_table_count"],
    )
    if profile["physical_head_count"] != 1:
        raise CoreStorageUnavailable("Current schema projection is missing or ambiguous.")
    storage = tuple(rec for rec in records if rec["record_role"] != "physical_profile")
    head = decode_head(
        [
            {name: rec["storage_sc_" + name] for name in COLUMNS}
            for rec in storage
            if rec["record_role"] == "storage_schema_current"
        ]
    )
    if not head["complete"]:
        return False, head["revision"]
    migrations, manifest = installed_schema("oracle")
    decode_current_admission_records(
        storage,
        migrations=migrations,
        schema_manifest=manifest,
        expected_store_id=revision.identity.store_id,
        expected_revision=revision,
        expected_history=history,
    )
    eligible = profile["physical_clock_eligibility"] == 1 and _guards_present(
        connection, destination.namespace
    )
    return eligible, head["revision"]


def writer_clock_eligible(transactions):
    """Audit once per protected structural generation, never once per clock read.

    Each use still observes the native context, both maintenance locks and the
    schema generation. Ordinary DML cannot change those protected facts. The
    clock itself and the original rollback-sensitive guards remain fresh.
    """
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

    connection, owner = transactions._connection, transactions._structural_profile_owner
    selected = (
        type(transactions) is OracleUnitOfWork
        and type(owner) is OracleConnectionOwner
        and owner._revision is not None
        and type(connection) is LeaseConnection
        and connection._lease._owner is owner._owner
    )
    state = owner._preparation.get(connection._lease) if selected else None
    if state is not None and getattr(owner, "_lifecycle_profile", False):
        _require_writer_profile_owner(transactions, owner, state)
        return owner._physical_profile(connection) is True
    if state is None:
        namespace = row(
            connection,
            "SELECT phase FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROWS ONLY",
        )
        return (namespace is None or namespace["phase"] == "ready") and change_tracking_eligible(
            connection
        )
    _require_writer_profile_owner(transactions, owner, state)
    head, context, managed_phase = _writer_profile_dependencies(connection, state["keys"])
    _require_writer_profile_owner(transactions, owner, state)
    if (
        head["complete"] != 1
        or managed_phase not in (None, "ready")
        or context[:3]
        != (owner.destination.user, owner.destination.namespace, owner.destination.user)
    ):
        return False
    key = owner._revision, owner._history, context, tuple(sorted(head.items()))
    # A same-borrow candidate has already passed the full audit under these
    # exact dependencies. The physical owner publishes it only after cleanup.
    candidate = transactions._writer_structural_candidate
    same_writer = (
        candidate is not None and candidate[0] is transactions._scope and candidate[1] == key
    )
    if (
        not same_writer
        and key != owner._structural_profile
        and not change_tracking_eligible(connection)
    ):
        return False
    transactions._writer_structural_candidate = transactions._scope, key
    transactions._structural_profile_candidate = key
    return True


def _require_writer_profile_owner(transactions, owner, state):
    from branespace.data_layer.oracle.database.locks import _lock_id
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    connection = transactions._connection
    connection._require_live()
    transactions.require_active(transactions._scope)
    if (
        not state["active"]
        or state["thread"] != get_ident()
        or state["lease"] is not connection._lease
        or state["native"] is not connection.native_for_validation()
        or state["keys"]
        != tuple(
            _lock_id(owner.destination.namespace, purpose)
            for purpose in ("initialization", "managed:barrier")
        )
        or owner._preparation.get(connection._lease) is not state
        or transactions._structural_profile_owner is not owner
    ):
        raise TransactionScopeError("Oracle writer structural custody changed.")


def _writer_profile_dependencies(connection, keys):
    """One bounded RPC, under the caller's native mutation checkpoint.

    CONVERT proves custody; REQUEST would silently reacquire a released lock.
    Both schema maintenance and managed grant/guard changes remain excluded.
    A current schema/role change cannot borrow the previous profile's audit.
    """
    from oracledb import DB_TYPE_CLOB

    from branespace.data_layer.common.transactions.schema_current import COLUMNS
    from branespace.data_layer.common.transactions.schema_current.maintenance import decode_head
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    with connection.cursor() as cursor:
        numeric = {"singleton", "format_version", "revision", "complete", "migration_count"}
        head = {name: cursor.var(int if name in numeric else str, size=4096) for name in COLUMNS}
        context = {
            name: cursor.var(str, size=4096)
            for name in ("principal", "namespace", "current_user", "proxy")
        }
        roles, managed = cursor.var(DB_TYPE_CLOB), cursor.var(str, size=128)
        cursor.execute(
            "BEGIN IF SYS.DBMS_LOCK.CONVERT(id=>:schema_lock,lockmode=>4,timeout=>0) <> 0 "
            "OR SYS.DBMS_LOCK.CONVERT(id=>:barrier_lock,lockmode=>4,timeout=>0) <> 0 "
            "THEN RAISE_APPLICATION_ERROR(-20023,'Writer maintenance custody changed'); END IF; "
            "SELECT SYS_CONTEXT('USERENV','SESSION_USER'),SYS_CONTEXT('USERENV','CURRENT_SCHEMA'),"
            "SYS_CONTEXT('USERENV','CURRENT_USER'),SYS_CONTEXT('USERENV','PROXY_USER'),"
            "(SELECT JSON_ARRAYAGG(role ORDER BY role RETURNING CLOB) FROM session_roles) "
            "INTO :principal,:namespace,:current_user,:proxy,:roles FROM dual; "
            "SELECT "
            + ",".join(COLUMNS)
            + " INTO "
            + ",".join(":" + name for name in COLUMNS)
            + " FROM core_schema_current; "
            "SELECT (SELECT phase FROM managed_namespace_history ORDER BY revision DESC "
            "FETCH FIRST 1 ROWS ONLY) INTO :managed_phase FROM dual; END;",
            head
            | context
            | dict(roles=roles, managed_phase=managed, schema_lock=keys[0], barrier_lock=keys[1]),
        )
        record = {name: value.getvalue() for name, value in head.items()}
        identity = tuple(value.getvalue() for value in context.values())
        role_value = roles.getvalue()
        enabled = json.loads(role_value.read()) if role_value is not None else []
        managed_phase = managed.getvalue()
    if (
        any(type(value) is not str or not value for value in identity[:3])
        or identity[3] is not None
        or type(enabled) is not list
        or any(type(role) is not str or not role for role in enabled)
        or enabled != sorted(set(enabled))
        or managed_phase is not None
        and type(managed_phase) is not str
    ):
        raise TransactionScopeError("Oracle writer structural context is invalid.")
    return decode_head((record,)), (*identity[:3], tuple(enabled)), managed_phase
