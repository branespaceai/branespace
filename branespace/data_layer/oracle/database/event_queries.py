"""Oracle identity lookups preserve typed, complete keys and canonical ordering."""

from branespace.data_layer.oracle.database.statements import rows
from branespace.data_layer.oracle.substrate.events import _event

# A candidate locator only. Ambiguous, non-scalar and oversized identities stay
# in the fallback bucket and still face the original full JSON predicate.
QUERY_OPERATION_LOOKUP = """CASE WHEN event_type='kernel.relevance.query_operation.recorded'
OR source='kernel.relevance.query' THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
RETURNING VARCHAR2(36) NULL ON ERROR), '?') ELSE '?' END END"""

CATALOG_OPERATION_LOOKUP = """CASE WHEN event_type IN (
'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
RETURNING VARCHAR2(36) NULL ON ERROR), '?') ELSE '?' END END"""

# Sparse creation locators retain a fallback for ambiguous, non-scalar and
# overlong values. They never replace the full typed canonical predicate.
CREATION_LOOKUPS = {
    field: (
        f"CASE WHEN event_type='kernel.{kind}.created' THEN "
        "CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN "
        f"COALESCE(JSON_VALUE(payload_json, '$.{field}.stringOnly()' "
        "RETURNING VARCHAR2(512) NULL ON ERROR), '?') ELSE '?' END END"
    )
    for field, kind in (("brane_id", "brane"), ("relation_id", "relation"))
}


EXECUTION_LOOKUPS = {
    field: (
        "CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN "
        f"CASE WHEN JSON_EXISTS(payload_json, '$?(@.{field}.type() == \"string\")') THEN "
        f"COALESCE(JSON_VALUE(payload_json, '$.{field}.stringOnly()' "
        "RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END"
    )
    for field in (
        "job_id",
        "run_id",
        "move_id",
        "invocation_id",
        "operation_id",
        "parent_operation_id",
        "capability_name",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "turn_id",
        "conversation_id",
        "source_id",
        "failure_id",
        "session_id",
        "input_id",
        "attempt_id",
        "generation_id",
        "request_key_digest",
    )
}


def execution_identity_match(field: str, parameter: str) -> str:
    """Sparse execution candidates; ambiguous/oversized records stay visible."""
    return f"({EXECUTION_LOOKUPS[field]}) IN (:{parameter}, '?') AND " + identity_match(
        field, parameter
    )


def creation_identity_match(field: str, parameter: str) -> str:
    """Only creation readers use this locator; all matching evidence remains."""
    return f"({CREATION_LOOKUPS[field]}) IN (:{parameter}, '?') AND " + identity_match(
        field, parameter
    )


def query_operation_match(parameter: str) -> str:
    return f"({QUERY_OPERATION_LOOKUP}) IN (:{parameter}, '?') AND " + identity_match(
        "operation_id", parameter
    )


def catalog_operation_match(parameter: str) -> str:
    """Locate catalog lineage without discarding malformed matching evidence."""
    return f"({CATALOG_OPERATION_LOOKUP}) IN (:{parameter}, '?') AND " + identity_match(
        "operation_id", parameter
    )


def identity_match(field: str, parameter: str | None = None) -> str:
    # Both identifiers are adapter-owned constants, never caller SQL.
    return (
        f'JSON_EXISTS(payload_json, \'$?(@.{field}.type() == "string" '
        f'&& @.{field} == $value)\' PASSING :{parameter or field} AS "value")'
    )


def identity_key(field: str) -> str:
    # Inventories retain malformed canonical identities as NULL for validation.
    # Oracle's default JSON scalar conversion must not turn numbers into strings
    # or silently truncate an overlong identity to a valid UUID prefix.
    value = f"JSON_VALUE(payload_json, '$.{field}' RETURNING VARCHAR2(36) NULL ON ERROR)"
    return (
        f"CASE WHEN JSON_EXISTS(payload_json, '$?(@.{field}.type() == \"string\")') "
        f"AND REGEXP_LIKE({value}, '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-"
        f"[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN {value} END"
    )


def identity_facts(connection, kinds, field, identity, *, first, limit=2):
    parameters = {f"kind{i}": kind for i, kind in enumerate(kinds)}
    placeholders = ",".join(":" + key for key in parameters)
    order = "ASC" if first else "DESC"
    match = identity_match(field, "identity")
    if field in CREATION_LOOKUPS and tuple(kinds) == (
        "kernel." + field.removesuffix("_id") + ".created",
    ):
        match = creation_identity_match(field, "identity")
    elif (
        field in EXECUTION_LOOKUPS
        and isinstance(identity, str)
        and len(identity.encode("utf-8")) <= 512
    ):
        match = execution_identity_match(field, "identity")
    return tuple(
        _event(record)
        for record in rows(
            connection,
            f"SELECT * FROM events WHERE event_type IN ({placeholders}) AND "
            + match
            + f" ORDER BY sequence {order} FETCH FIRST :limit ROWS ONLY",
            parameters | {"identity": identity, "limit": limit},
        )
    )
