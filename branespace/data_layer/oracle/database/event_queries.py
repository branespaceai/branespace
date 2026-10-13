"""Oracle identity lookups preserve typed, complete keys and canonical ordering."""

from branespace.data_layer.oracle.database.statements import rows
from branespace.data_layer.oracle.substrate.events import _event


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
    return tuple(
        _event(record)
        for record in rows(
            connection,
            f"SELECT * FROM events WHERE event_type IN ({placeholders}) AND "
            + identity_match(field, "identity")
            + f" ORDER BY sequence {order} FETCH FIRST :limit ROWS ONLY",
            parameters | {"identity": identity, "limit": limit},
        )
    )
