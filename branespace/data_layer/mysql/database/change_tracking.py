"""Native MySQL mutation evidence; committed data and unrolled session activity."""

import json
from dataclasses import dataclass
from hashlib import sha256

from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES, _VECTOR_VIEWS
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


@dataclass(frozen=True, slots=True)
class MutationProfile:
    """Audited inputs; reuse requires fresh protected maintenance evidence."""

    context: tuple[str, str, str]
    namespace_revision: int | None
    grants_digest: str
    layouts_digest: str
    triggers_digest: str


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def change_tracking_eligible(connection):
    return capture_mutation_profile(connection) is not None


def revision_query_parts():
    """Compose the clock only inside an eligible, owned fixed read."""
    return (
        ["committed_change_input AS (SELECT 1 AS singleton)"],
        [
            "SELECT 'committed_change' AS record_role,'1' AS record_key,"
            "CAST(NULL AS SIGNED) AS record_position FROM committed_change_input"
        ],
        [
            "committed_clock.revision AS committed_change_revision",
            "CASE WHEN k.record_role='committed_change' THEN DATABASE() "
            "END AS committed_change_namespace",
        ],
        [
            "LEFT JOIN mysql_storage_changes committed_clock "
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
        selector = record["record_role"], record["record_key"], record["record_position"]
    except KeyError, TypeError:
        raise TransactionScopeError("Committed-change evidence is invalid.") from None
    if (
        selector != ("committed_change", "1", None)
        or type(namespace) is not str
        or not namespace
        or type(revision) is not int
        or revision < 0
    ):
        raise TransactionScopeError("Committed-change evidence is invalid.")
    return namespace, revision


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
    """Fresh protected clock in this exact immutable native snapshot.

    Closed selected acquisitions may reuse the exact complete structural
    generation; their original native witnesses and post-cleanup confirmation
    remain mandatory. An ineligible runtime uses fresh payload reads.
    """
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None or not transactions._read_profile_eligible():
        return None
    record = row(
        connection,
        "SELECT revision,DATABASE() AS namespace FROM mysql_storage_changes WHERE singleton=1",
    )
    if (
        record is None
        or type(record["revision"]) is not int
        or record["revision"] < 0
        or type(record["namespace"]) is not str
        or not record["namespace"]
        or transactions._observation_witness() is not witness
    ):
        return None
    return record["namespace"], record["revision"]


def writer_profile_dependencies(connection):
    """Fresh complete dependencies after this writer acquired its database gate.

    Namespace draining need not change the schema head. Read both in the first
    protected snapshot, with native context, before selecting an audited profile.
    This is not admission or a replacement for the original native witnesses.
    """
    from branespace.data_layer.common.transactions.schema_current.maintenance import decode_head
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    records = rows(
        connection,
        "SELECT head.*,DATABASE() AS profile_database,CURRENT_USER() AS profile_principal,"
        "CURRENT_ROLE() AS profile_roles,namespace.revision AS profile_namespace_revision,"
        "namespace.phase AS profile_namespace_phase FROM core_schema_current head "
        "LEFT JOIN (SELECT revision,phase FROM managed_namespace_history "
        "ORDER BY revision DESC LIMIT 1) namespace ON 1=1 LIMIT 2",
    )
    if len(records) != 1:
        raise CoreStorageUnavailable("Writer structural dependencies are missing or ambiguous.")
    head = dict(records[0])
    try:
        context = tuple(
            head.pop(name) for name in ("profile_database", "profile_principal", "profile_roles")
        )
        revision = head.pop("profile_namespace_revision")
        phase = head.pop("profile_namespace_phase")
    except KeyError:
        raise CoreStorageUnavailable("Writer structural dependencies are malformed.") from None
    head = decode_head((head,))
    if (
        head["complete"] != 1
        or any(type(value) is not str or not value for value in context)
        or context[2] != "NONE"
    ):
        return None
    if (revision, phase) != (None, None) and (
        type(revision) is not int or not 1 <= revision < 2**63 or phase != "ready"
    ):
        return None
    return head, context, revision


def capture_mutation_profile(connection):
    """Use an audited selected transport, or fully audit a standalone caller.

    Runtime roles have no DDL or grant authority. Supported personal maintenance
    holds initialization custody and enters the same writer gate before DDL;
    managed maintenance publishes its non-ready phase under that gate first.
    Direct administrator changes remain outside this cooperative boundary.
    """
    import re

    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.mysql.runtime.privileges import (
        CORE_PROTECTED_TABLES,
        _grants,
        runtime_routine_grant,
    )
    from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if type(connection) is LeaseConnection:
        owner = getattr(connection._lease._owner, "_physical_profile_owner", None)
        if type(owner) is MySQLRuntimeConnections and owner._revision is not None:
            return owner.clock_profile(connection)

    context = row(
        connection,
        "SELECT DATABASE() AS db,CURRENT_USER() AS principal,CURRENT_ROLE() AS roles",
    )
    if context is None or any(type(value) is not str or not value for value in context.values()):
        return None
    if context["roles"] != "NONE":
        return None
    database = context["db"]
    # An already-started managed preparation may be between its journal writer
    # and DDL. It cannot issue a reusable mutation profile until it is ready.
    namespace = row(
        connection,
        "SELECT revision,phase FROM managed_namespace_history ORDER BY revision DESC LIMIT 1",
    )
    if namespace is not None and namespace["phase"] != "ready":
        return None
    try:
        grants = tuple(_grants(connection))
    except CoreStorageUnavailable:
        return None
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
            or match[2] not in _SUBSTRATE_TABLES | _VECTOR_VIEWS | record_tables
        ):
            return None
        allowed = (
            {"SELECT"}
            if match[2] in set(CORE_PROTECTED_TABLES) | _VECTOR_VIEWS
            else {"SELECT", "INSERT", "UPDATE", "DELETE"}
        )
        if match[2] in {"oauth_resource_use_global", "routing_profile_global"}:
            allowed = {"SELECT", "UPDATE"}
        if match[2] in record_tables:
            allowed = {"SELECT", "INSERT"}
        if not privileges <= allowed:
            return None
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
                return None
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
            return None
        # The operator-owned journal retains the exact compiled definition.
        # Merely finding clock text in a body could accept an altered trigger
        # that comments out or conditionally skips the mutation observation.
        definition = (
            f"CREATE TRIGGER `{name}` BEFORE INSERT ON `{table}` FOR EACH ROW " + trigger["body"]
        )
        if definitions.get(name) != "sha256:" + sha256(definition.encode()).hexdigest():
            return None
    return MutationProfile(
        (database, context["principal"], context["roles"]),
        None if namespace is None else namespace["revision"],
        _digest(sorted((sorted(privileges), target) for privileges, target in grants)),
        _digest(
            sorted(record_objects, key=lambda item: (item["object_name"], item["object_kind"]))
        ),
        _digest(present),
    )
