"""Closed MySQL 8.4 catalog; mutable AUTO_INCREMENT counters are separate facts."""

import json
import re

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES, _VECTOR_VIEWS
from branespace.data_layer.mysql.database.migrations import (
    COMMAND_PROCEDURES,
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.mysql.database.statements import row, rows
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) is None:
        raise CoreStorageUnavailable("MySQL recovery identifier is invalid.")
    return "`" + value + "`"


def sequence_states(connection):
    return rows(
        connection,
        "SELECT c.TABLE_NAME AS table_name,c.COLUMN_NAME AS column_name,"
        "t.AUTO_INCREMENT AS last_number FROM information_schema.COLUMNS c "
        "JOIN information_schema.TABLES t ON t.TABLE_SCHEMA=c.TABLE_SCHEMA AND t.TABLE_NAME=c.TABLE_NAME "
        "WHERE c.TABLE_SCHEMA=DATABASE() AND c.EXTRA='auto_increment' ORDER BY c.TABLE_NAME,c.COLUMN_NAME",
    )


def _definition(connection, kind, name):
    facts = row(connection, "SHOW CREATE " + kind + " " + identifier(name))
    key = {
        "TABLE": "Create Table",
        "VIEW": "Create View",
        "TRIGGER": "SQL Original Statement",
        "PROCEDURE": "Create Procedure",
        "FUNCTION": "Create Function",
    }[kind]
    value = facts[key]
    if type(value) is not str:
        raise CoreStorageUnavailable("MySQL native object definition is unavailable.")
    # Definer identity is supplied by the deployment's dedicated operator. All
    # executable text and object security mode remain part of the fingerprint.
    if kind in {"VIEW", "TRIGGER", "PROCEDURE", "FUNCTION"}:
        value = re.sub(r"\ADEFINER=", "DEFINER=", value)
        value = re.sub(
            r'(?<=CREATE )DEFINER=[`"](?:[^`"]+)[`"]@[`"](?:[^`"]+)[`"] ', "", value, count=1
        )
        value = re.sub(
            r'(ALGORITHM=\w+ )DEFINER=[`"](?:[^`"]+)[`"]@[`"](?:[^`"]+)[`"] ', r"\1", value, count=1
        )
    if kind == "VIEW":
        database = row(connection, "SELECT DATABASE() AS name")["name"]
        identifier(database)
        # SHOW CREATE qualifies view references with the selected database.
        # Normalize only identifier tokens; SQL string literals remain exact.
        pattern = r"'[^']*(?:''[^']*)*'|(?P<namespace>[`\"]" + re.escape(database) + r"[`\"]\.)"
        value = re.sub(pattern, lambda match: "" if match.group("namespace") else match[0], value)
    if kind == "TABLE":
        # mysqldump makes the charset implied by this exact collation explicit.
        # Normalize only a column's redundant type clause, not SQL literals,
        # defaults, checks or the collation itself. Typed column metadata is
        # independently included in the catalog.
        value = re.sub(
            r'(?m)^(  ["`][a-z][a-z0-9_]*["`] '
            r"(?:varchar\([0-9]+\)|char\([0-9]+\)|(?:long)?text))"
            r" CHARACTER SET utf8mb4(?= COLLATE utf8mb4_0900_bin(?: |,|$))",
            r"\1",
            value,
        )
        # SHOW CREATE emits this option after the final closing parenthesis.
        # Never replace a matching phrase inside a column default or CHECK.
        head, separator, tail = value.rpartition(") ENGINE=")
        value = head + separator + re.sub(r" AUTO_INCREMENT=[0-9]+(?= |$)", "", tail)
    return value


def read_catalog(
    connection,
    *,
    transactions=None,
    runtime=None,
    tables=None,
    captured_grants=None,
    migrations=None,
):
    from branespace.data_layer.mysql.extensions.record_recovery import (
        manifest_objects,
        read_record_objects,
    )

    records = read_record_objects(
        connection, transactions=transactions, runtime=runtime, captured_grants=captured_grants
    )
    record_tables = {obj.name for obj, _, _ in manifest_objects(records) if obj.kind == "table"}
    admitted_tables = (_SUBSTRATE_TABLES if tables is None else frozenset(tables)) | record_tables
    version = row(connection, "SELECT VERSION() AS version")["version"]
    if not version.startswith("8.4.") or "mariadb" in version.lower():
        raise CoreStorageUnavailable("MySQL recovery requires its admitted 8.4 profile.")
    tables = rows(
        connection,
        "SELECT TABLE_NAME AS table_name,ENGINE AS engine,TABLE_COLLATION AS collation,"
        "CREATE_OPTIONS AS options FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME",
    )
    if (
        {item["table_name"] for item in tables} != admitted_tables
        or len(tables) != len(admitted_tables)
        or any(
            item["engine"] != "InnoDB" or item["collation"] != "utf8mb4_0900_bin" or item["options"]
            for item in tables
        )
    ):
        raise CoreStorageUnavailable("MySQL recovery table profile is unsupported.")
    columns = rows(
        connection,
        "SELECT TABLE_NAME AS table_name,ORDINAL_POSITION AS column_id,"
        "COLUMN_NAME AS column_name,DATA_TYPE AS data_type,COLUMN_TYPE AS column_type,"
        "IS_NULLABLE AS nullable,COLUMN_DEFAULT AS default_value,COLLATION_NAME AS collation,"
        "EXTRA AS extra,GENERATION_EXPRESSION AS expression FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION",
    )
    columns = [item for item in columns if item["table_name"] in admitted_tables]
    if any(
        item["data_type"]
        not in {
            "varchar",
            "char",
            "longtext",
            "text",
            "bigint",
            "tinyint",
            "int",
            "decimal",
            "double",
            "binary",
            "varbinary",
            "blob",
            "longblob",
        }
        or (
            item["expression"]
            and not (
                (
                    item["table_name"] == "relevance_vector_memberships"
                    and item["column_name"] == "open_member"
                    and item["extra"] == "STORED GENERATED"
                )
                or (
                    item["table_name"] == "notification_attention"
                    and item["column_name"] in {"inbox_state", "unread_state"}
                    and item["extra"] == "VIRTUAL GENERATED"
                )
                or (
                    item["table_name"] == "relevance_host_projection_coordination"
                    and item["column_name"] == "source_plugin_key"
                    and item["extra"] == "VIRTUAL GENERATED INVISIBLE"
                )
                or (
                    item["table_name"]
                    in {
                        "conversation_routing_attempts",
                        "conversation_pending_inputs",
                        "scheduled_occurrences",
                    }
                    and item["column_name"] == "intake_candidate"
                    and item["extra"] == "VIRTUAL GENERATED INVISIBLE"
                )
                or item["table_name"] == "events"
                and (
                    item["column_name"]
                    in {
                        "oauth_slot_digest",
                        "oauth_registration_id",
                        "oauth_selection_id",
                        "remote_source_id",
                        "oauth_connection_id",
                        "oauth_resource_identity",
                        "oauth_ceremony_subject_id",
                        "oauth_ceremony_authorization_id",
                        "oauth_ceremony_connection_id",
                        "oauth_ceremony_profile_id",
                        "oauth_refresh_scope_digest",
                        "oauth_use_kind",
                        "oauth_use_identity",
                        "oauth_use_binding",
                        "oauth_use_present",
                        "routing_profile_id",
                    }
                    and item["extra"] == "VIRTUAL GENERATED"
                    or item["column_name"]
                    in {
                        "storage_effective_admission",
                        "context_operation_key",
                        "accepted_conversation_prefix",
                        "accepted_turn_prefix",
                        "correlation_job_id",
                        "correlation_move_id",
                        "correlation_invocation_id",
                        "correlation_run_id",
                        "correlation_operation_id",
                        "correlation_parent_operation_id",
                        "correlation_capability_name",
                        "correlation_agent_run_invocation_id",
                        "correlation_child_model_invocation_id",
                        "correlation_turn_id",
                        "correlation_conversation_id",
                        "correlation_brane_id",
                        "correlation_relation_id",
                        "correlation_source_id",
                        "correlation_failure_id",
                        "correlation_session_id",
                        "correlation_input_id",
                        "correlation_attempt_id",
                        "correlation_generation_id",
                        "correlation_request_key_digest",
                        "permission_coordinate",
                        "scoped_permission_coordinate",
                        "ownership_resource_candidate",
                    }
                    and item["extra"] == "STORED GENERATED"
                )
                or (
                    item["table_name"] == "operational_failures"
                    and item["column_name"]
                    in {"scope_operation", "scope_scope_id", "scope_plugin_id"}
                    and item["extra"] == "STORED GENERATED"
                )
            )
        )
        for item in columns
    ):
        raise CoreStorageUnavailable("MySQL recovery contains an unsupported native value type.")
    foreign = rows(
        connection,
        "SELECT TABLE_NAME AS table_name,CONSTRAINT_NAME AS constraint_name,"
        "COLUMN_NAME AS column_name,ORDINAL_POSITION AS position,REFERENCED_TABLE_NAME AS parent_table,"
        "REFERENCED_COLUMN_NAME AS parent_column FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA=DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL "
        "AND REFERENCED_TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,CONSTRAINT_NAME,ORDINAL_POSITION",
    )
    external = row(
        connection,
        "SELECT COUNT(*) AS n FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA=DATABASE() AND REFERENCED_TABLE_SCHEMA<>DATABASE()",
    )
    if external["n"]:
        raise CoreStorageUnavailable("MySQL recovery cannot contain foreign database references.")
    views = rows(
        connection,
        "SELECT TABLE_NAME AS view_name FROM information_schema.VIEWS "
        "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME",
    )
    expected_views = (
        _VECTOR_VIEWS if "relevance_artifact_scopes" in admitted_tables else frozenset()
    )
    if {item["view_name"] for item in views} != expected_views:
        raise CoreStorageUnavailable("MySQL recovery view inventory differs.")
    routines = rows(
        connection,
        (
            "SELECT ROUTINE_NAME AS name,ROUTINE_TYPE AS kind FROM information_schema.ROUTINES "
            "WHERE ROUTINE_SCHEMA=DATABASE() ORDER BY ROUTINE_NAME"
        ),
    )
    migration_names = (
        COMMAND_PROCEDURES if migrations is None else {item.name for item in migrations}
    )
    procedure_names = {"core_acquire_writer", "core_trigger_inventory"}
    procedure_names.update(
        name for migration, name in COMMAND_PROCEDURES.items() if migration in migration_names
    )
    expected_routines = {(name, "PROCEDURE") for name in procedure_names}
    if "conversation_intake_heads" in admitted_tables:
        expected_routines.add(("intake_json_key_count", "FUNCTION"))
    if {(item["name"], item["kind"]) for item in routines} != expected_routines or row(
        connection,
        "SELECT COUNT(*) AS n FROM information_schema.EVENTS WHERE EVENT_SCHEMA=DATABASE()",
    )["n"]:
        raise CoreStorageUnavailable("MySQL recovery contains an unexpected executable object.")
    routines = [
        item | {"definition": _definition(connection, item["kind"], item["name"])}
        for item in routines
    ]
    triggers = rows(
        connection,
        "SELECT TRIGGER_NAME AS trigger_name,EVENT_OBJECT_TABLE AS table_name,"
        "EVENT_MANIPULATION AS operation,ACTION_TIMING AS timing,ACTION_ORDER AS ordering,"
        "SQL_MODE AS sql_mode,CHARACTER_SET_CLIENT AS charset,COLLATION_CONNECTION AS collation,"
        "DATABASE_COLLATION AS database_collation FROM information_schema.TRIGGERS "
        "WHERE TRIGGER_SCHEMA=DATABASE() ORDER BY EVENT_OBJECT_TABLE,ACTION_TIMING,EVENT_MANIPULATION,ACTION_ORDER",
    )
    if not triggers or any(item["table_name"] not in admitted_tables for item in triggers):
        raise CoreStorageUnavailable("MySQL recovery trigger inventory differs.")
    for item in tables:
        item["definition"] = _definition(connection, "TABLE", item["table_name"])
    for item in views:
        item["definition"] = _definition(connection, "VIEW", item["view_name"])
    for item in triggers:
        item["definition"] = _definition(connection, "TRIGGER", item["trigger_name"])
    identities = [
        {"table_name": c["table_name"], "column_name": c["column_name"]}
        for c in columns
        if c["extra"] == "auto_increment"
    ]
    return {
        "mysql_series": "8.4",
        "record_fields": records,
        "tables": tables,
        "columns": columns,
        "foreign": foreign,
        "triggers": triggers,
        "views": views,
        "identities": identities,
        "routines": routines,
    }


def validate_foreign_references(connection, catalog):
    """Re-enabling FOREIGN_KEY_CHECKS does not validate already inserted rows."""
    groups = {}
    for item in catalog["foreign"]:
        groups.setdefault((item["table_name"], item["constraint_name"]), []).append(item)
    for (table, _name), columns in groups.items():
        present = " AND ".join(
            "c." + identifier(c["column_name"]) + " IS NOT NULL" for c in columns
        )
        equal = " AND ".join(
            "p." + identifier(c["parent_column"]) + "=c." + identifier(c["column_name"])
            for c in columns
        )
        if row(
            connection,
            "SELECT 1 AS missing FROM "
            + identifier(table)
            + " c WHERE "
            + present
            + " AND NOT EXISTS (SELECT 1 FROM "
            + identifier(columns[0]["parent_table"])
            + " p WHERE "
            + equal
            + ") LIMIT 1",
        ):
            raise CoreStorageUnavailable("MySQL replacement has an unresolved foreign reference.")
    from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

    MySQLUnitOfWork(connection)._validate_deferred_references()


def catalog_profile(catalog, *, migrations=None):
    from branespace.data_layer.mysql.extensions.record_recovery import fixed_record_catalog

    catalog = fixed_record_catalog(catalog)
    return {
        "schema_version": 1,
        "mysql_series": "8.4",
        "migration_digest": manifest_digest(migrations),
        "catalog_digest": storage_payload_digest(catalog),
        "tables": sorted(item["table_name"] for item in catalog["tables"]),
    }


def require_catalog(
    connection,
    *,
    transactions=None,
    runtime=None,
    migrations=None,
    expected_profile=None,
    captured_grants=None,
):
    require_migration_history(connection, complete=True, migrations=migrations)
    try:
        expected = (
            expected_profile
            if expected_profile is not None
            else json.loads(
                resources.files(__package__).joinpath("fingerprint_profile.json").read_text()
            )
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("MySQL recovery catalog profile is unavailable.") from None
    catalog = read_catalog(
        connection,
        transactions=transactions,
        runtime=runtime,
        tables=expected["tables"],
        captured_grants=captured_grants,
        migrations=migrations,
    )
    if catalog_profile(catalog, migrations=migrations) != expected:
        raise CoreStorageUnavailable("MySQL schema differs from its admitted recovery profile.")
    return catalog
