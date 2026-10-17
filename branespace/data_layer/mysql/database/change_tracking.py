"""Native MySQL mutation evidence; committed data and unrolled session activity."""

from hashlib import sha256

from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.mysql.database.statements import execute, row, rows

_GUARD_BODY = (
    "BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; "
    "IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,"
    "MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; "
    "SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END"
)


def _trigger(table, operation):
    return "mysql_changed_" + sha256((table + ":" + operation).encode()).hexdigest()[:16]


def change_tracking_statements(*, tables=_SUBSTRATE_TABLES, include_inventory=True):
    result = []
    for table in sorted(tables - {"mysql_storage_changes"}):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            result.append(
                f"CREATE TRIGGER {_trigger(table, operation)} BEFORE {operation} ON {table} FOR EACH ROW "
                + _GUARD_BODY
            )
    # INFORMATION_SCHEMA filtering uses the invoker even through a definer
    # view. A definer routine executes the catalog read under the operator and
    # exposes only this database's metadata, with no runtime TRIGGER authority.
    if include_inventory:
        result.append(
            "CREATE PROCEDURE core_trigger_inventory() SQL SECURITY DEFINER READS SQL DATA "
            "SELECT TRIGGER_NAME AS "
            "trigger_name,EVENT_OBJECT_TABLE AS table_name,EVENT_MANIPULATION AS "
            "operation,ACTION_TIMING AS timing,ACTION_ORIENTATION AS "
            "orientation,ACTION_STATEMENT AS body FROM information_schema.TRIGGERS WHERE "
            "TRIGGER_SCHEMA=DATABASE()"
        )
    return tuple(result)


def install_change_tracking(connection):
    for statement in change_tracking_statements():
        execute(connection, statement)


def change_tracking_eligible(connection):
    import re

    from branespace.data_layer.mysql.runtime.privileges import (
        CORE_PROTECTED_TABLES,
        _grants,
        runtime_routine_grant,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    database = row(connection, "SELECT DATABASE() AS db")["db"]
    try:
        grants = tuple(_grants(connection))
    except CoreStorageUnavailable:
        return False
    record_objects = rows(
        connection,
        "SELECT object_name,object_kind,definition_digest FROM plugin_record_field_objects",
    )
    record_tables = {
        item["object_name"] for item in record_objects if item["object_kind"] == "table"
    }
    definitions = {
        item["object_name"]: item["definition_digest"]
        for item in record_objects
        if item["object_kind"] == "trigger"
    }
    for privileges, target in grants:
        if target == "*.*" and privileges == {"USAGE"}:
            continue
        if runtime_routine_grant(privileges, target, database):
            continue
        match = re.fullmatch(r'[`"]([^`"]+)[`"]\.[`"]([^`"]+)[`"]', target)
        if (
            match is None
            or match[1] != database
            or match[2] not in _SUBSTRATE_TABLES | record_tables
        ):
            return False
        allowed = (
            {"SELECT"}
            if match[2] in CORE_PROTECTED_TABLES
            else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        )
        if match[2] in record_tables:
            allowed = {"SELECT", "INSERT"}
        if not privileges <= allowed:
            return False
    present = {r["trigger_name"]: r for r in rows(connection, "CALL core_trigger_inventory()")}
    for table in _SUBSTRATE_TABLES - {"mysql_storage_changes"}:
        for operation in ("INSERT", "UPDATE", "DELETE"):
            name = _trigger(table, operation)
            if present.get(name) != {
                "trigger_name": name,
                "table_name": table,
                "operation": operation,
                "timing": "BEFORE",
                "orientation": "ROW",
                "body": _GUARD_BODY,
            }:
                return False
    for table in record_tables:
        name = table + "_ins"
        trigger = present.get(name)
        if trigger is None or trigger != {
            "trigger_name": name,
            "table_name": table,
            "operation": "INSERT",
            "timing": "BEFORE",
            "orientation": "ROW",
            "body": trigger["body"],
        }:
            return False
        # The operator-owned journal retains the exact compiled definition.
        # Merely finding clock text in a body could accept an altered trigger
        # that comments out or conditionally skips the mutation observation.
        definition = (
            f"CREATE TRIGGER `{name}` BEFORE INSERT ON `{table}` FOR EACH ROW " + trigger["body"]
        )
        if definitions.get(name) != "sha256:" + sha256(definition.encode()).hexdigest():
            return False
    return True
