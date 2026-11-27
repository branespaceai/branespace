"""Dedicated MySQL accounts with closed per-table runtime authority."""

import re
from hashlib import sha256

from branespace.data_layer.mysql.database.connection import (
    _RECORD_FIELD_TABLES,
    _SUBSTRATE_TABLES,
    _VECTOR_VIEWS,
    MySQLDestination,
    open_connection,
)
from branespace.data_layer.mysql.database.migrations import COMMAND_PROCEDURES
from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

CORE_PROTECTED_TABLES = (
    "notification_projection_state",
    "conversation_intake_heads",
    "conversation_turn_heads",
    "worker_wake_state",
    "turn_projection_changes",
    "input_projection_changes",
    "event_type_heads",
    "job_event_heads",
    "agent_relation_targets",
    "agent_job_invocations",
    "scheduled_current_events",
    "conversation_relevance_state",
    "local_identity_fact_state",
    "scoped_grant_fact_state",
    "settings_fact_state",
    "scoped_grant_invalid_state",
    "oauth_ceremony_projection_state",
    "oauth_resource_use_projection_state",
    "routing_profile_projection_state",
    "core_schema_current",
    *sorted(_RECORD_FIELD_TABLES),
    "core_write_serialization",
    "managed_namespace_history",
    "managed_migration_steps",
    "core_initialization_intent",
    "core_schema_migrations",
    "core_storage_identity",
    "core_storage_history_receipts",
    "core_history_deletion_exclusions",
    "mysql_storage_changes",
)
MANAGED_PROTECTED_TABLES = CORE_PROTECTED_TABLES
RUNTIME_ROUTINES = frozenset(
    {
        "core_acquire_writer",
        "core_trigger_inventory",
        *COMMAND_PROCEDURES.values(),
    }
)


def _account(destination):
    return "'" + destination.user + "'@'" + destination.account_host + "'"


def _grants(connection):
    for record in rows(connection, "SHOW GRANTS FOR CURRENT_USER"):
        value = next(iter(record.values()))
        match = re.fullmatch(r'GRANT (.+) ON (.+) TO ([`"][^`"]+[`"]@[`"][^`"]+[`"])(.*)', value)
        if match is None or match[4]:
            raise CoreStorageUnavailable(
                "MySQL role, proxy or delegated authority is not admitted."
            )
        yield set(match[1].split(", ")), match[2]


def require_runtime_privileges(
    connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES, credential_probe=False
):
    identity = row(connection, "SELECT CURRENT_USER() AS principal,DATABASE() AS db")
    if identity != {
        "principal": runtime.user + "@" + runtime.account_host,
        "db": None if credential_probe else runtime.database,
    }:
        raise CoreStorageUnavailable("MySQL runtime principal differs from its binding.")
    record_tables = set()
    if not credential_probe:
        record_tables = {
            item["object_name"]
            for item in rows(
                connection,
                "SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table'",
            )
        }
    for privileges, target in _grants(connection):
        if target == "*.*" and privileges == {"USAGE"}:
            continue
        if runtime_routine_grant(privileges, target, runtime.database):
            continue
        match = re.fullmatch(r'[`"]([^`"]+)[`"]\.[`"]([^`"]+)[`"]', target)
        if (
            match is None
            or match[1] != runtime.database
            or match[2] not in _SUBSTRATE_TABLES | _VECTOR_VIEWS | record_tables
        ):
            raise CoreStorageUnavailable("MySQL runtime has authority outside its selected tables.")
        table = match[2]
        allowed = (
            {"SELECT"}
            if table in set(protected_tables) | _VECTOR_VIEWS
            else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        )
        if table in {"oauth_resource_use_global", "routing_profile_global"}:
            allowed = {"SELECT", "UPDATE"}
        if table == "events" or table in record_tables:
            allowed = {"SELECT", "INSERT"}
        if not privileges <= allowed:
            raise CoreStorageUnavailable(
                "MySQL runtime has maintenance or protected mutation authority."
            )


def runtime_routine_grant(privileges, target, database):
    match = re.fullmatch(r'PROCEDURE [`"]([^`"]+)[`"]\.[`"]([^`"]+)[`"]', target)
    return (
        match is not None
        and match[1] == database
        and match[2] in RUNTIME_ROUTINES
        and privileges == {"EXECUTE"}
    )


def recovery_database(database):
    return "brane_recovery_" + sha256(database.encode("utf-8")).hexdigest()[:32]


def _require_operator(connection, database, *, recovery=False):
    # The operator may grant only the selected database's object rights.
    # Recovery optionally admits one exact separate workspace WITHOUT delegation.
    # Credentials never reach a teammate or the ordinary runtime.
    found = workspace = False
    partial = row(connection, "SELECT @@GLOBAL.partial_revokes AS enabled")["enabled"]
    # Database grants use SQL wildcard semantics unless partial revocation is
    # enabled. A literal underscore in the selected name must not authorize peers.
    expected = database if partial else database.replace("_", r"\_")
    workspace_name = recovery_database(database)
    workspace_target = workspace_name if partial else workspace_name.replace("_", r"\_")
    for record in rows(connection, "SHOW GRANTS FOR CURRENT_USER"):
        value = next(iter(record.values()))
        if value.startswith("GRANT USAGE ON *.* TO "):
            continue
        match = re.fullmatch(
            r'GRANT ALL PRIVILEGES ON [`"]([^`"]+)[`"]\.\* TO [`"][^`"]+[`"]@[`"][^`"]+[`"] WITH GRANT OPTION',
            value,
        )
        if match is not None and match[1] == expected:
            found = True
            continue
        workspace_match = re.fullmatch(
            r'GRANT ALL PRIVILEGES ON [`"]([^`"]+)[`"]\.\* TO [`"][^`"]+[`"]@[`"][^`"]+[`"]', value
        )
        if workspace_match is not None and workspace_match[1] == workspace_target:
            workspace = True
            continue
        raise CoreStorageUnavailable(
            "MySQL operator authority must be confined to its database and exact recovery workspace."
        )
    if not found:
        raise CoreStorageUnavailable("MySQL operator lacks its dedicated database grant.")
    if recovery and not workspace:
        raise CoreStorageUnavailable(
            f"MySQL recovery needs administrator-provisioned ALL PRIVILEGES without GRANT OPTION on {workspace_name}."
        )


def probe_initialization_credentials(operator, runtime):
    if type(operator) is not MySQLDestination or type(runtime) is not MySQLDestination:
        raise CoreStorageUnavailable("MySQL setup target is invalid.")
    coordinates = (
        "host",
        "port",
        "database",
        "tls_ca_certificate",
        "local_tcp",
        "tls_root_certificate",
        "tls_root_sha256",
    )
    if operator.user == runtime.user or any(
        getattr(operator, n) != getattr(runtime, n) for n in coordinates
    ):
        raise CoreStorageUnavailable("MySQL setup requires separate exact-target accounts.")
    with open_connection(operator, namespace_required=False) as connection:
        _require_operator(connection, operator.database)
        if rows(
            connection,
            "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() LIMIT 1",
        ):
            raise CoreStorageUnavailable("MySQL setup requires an empty dedicated database.")
    with open_connection(runtime, namespace_required=False, select_database=False) as connection:
        require_runtime_privileges(connection, runtime, credential_probe=True)


def require_maintenance_privileges(connection, runtime):
    """Read the configured operator's current, database-confined grant authority."""
    identity = row(connection, "SELECT CURRENT_USER() AS principal,DATABASE() AS db")
    if (
        identity["db"] != runtime.database
        or identity["principal"] == runtime.user + "@" + runtime.account_host
    ):
        raise CoreStorageUnavailable("MySQL runtime grants require separate operator custody.")
    _require_operator(connection, runtime.database)


def grant_runtime_access(connection, runtime, *, protected_tables=CORE_PROTECTED_TABLES):
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

    if in_transaction(connection):
        raise CoreStorageUnavailable("MySQL grants cannot commit an application transaction.")
    require_maintenance_privileges(connection, runtime)
    present = {
        r["name"]
        for r in rows(
            connection,
            "SELECT TABLE_NAME AS name FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()",
        )
    }
    native_tables = set()
    if present - (_SUBSTRATE_TABLES | _VECTOR_VIEWS):
        from branespace.data_layer.mysql.extensions.record_recovery import (
            manifest_objects,
            read_record_objects,
        )

        native_tables = {
            obj.name
            for obj, _, _ in manifest_objects(read_record_objects(connection, runtime=runtime))
            if obj.kind == "table"
        }
    if present != _SUBSTRATE_TABLES | _VECTOR_VIEWS | native_tables:
        raise CoreStorageUnavailable("MySQL runtime schema inventory differs.")
    change = begin_profile_change(connection, "mysql")
    # Dynamic grants keep their own exact journal; never broaden them here.
    for table in sorted(present - native_tables):
        privileges = (
            "SELECT"
            if table in set(protected_tables) | _VECTOR_VIEWS
            else "SELECT, INSERT, UPDATE, DELETE"
        )
        if table == "events":
            privileges = "SELECT, INSERT"
        if table in {"oauth_resource_use_global", "routing_profile_global"}:
            privileges = "SELECT, UPDATE"
        # Never revoke unrelated grants speculatively. The independent runtime
        # probe rejects any excess authority, including inherited roles.
        execute(
            connection,
            f"GRANT {privileges} ON `{runtime.database}`.`{table}` TO {_account(runtime)}",
        )

    for routine in sorted(RUNTIME_ROUTINES):
        execute(
            connection,
            f"GRANT EXECUTE ON PROCEDURE `{runtime.database}`.`{routine}` TO {_account(runtime)}",
        )
    with open_connection(runtime) as check:
        require_runtime_privileges(check, runtime, protected_tables=protected_tables)
    transactions = MySQLUnitOfWork(connection)
    with transactions.transaction() as scope:
        complete_profile_change(connection, "mysql", change, transactions=transactions, scope=scope)
