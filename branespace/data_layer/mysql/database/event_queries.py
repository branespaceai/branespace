"""MySQL identity lookups preserve typed, complete keys and canonical ordering."""

from branespace.data_layer.mysql.database.statements import rows
from branespace.data_layer.mysql.substrate.events import _correlation, _event


def identity_match(field: str, parameter: str | None = None) -> str:
    # Both identifiers are adapter-owned constants, never caller SQL.
    return (
        f"((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
        f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
        f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin)) END)='string' AND "
        f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %("
        f"{parameter or field}"
        f")s)"
    )


def identity_key(field: str) -> str:
    # Inventories retain malformed canonical identities as NULL for validation.
    # MySQL's default JSON scalar conversion must not turn numbers into strings
    # or silently truncate an overlong identity to a valid UUID prefix.
    value = (
        f"(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
        f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
        f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
        f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) END END)"
    )
    return (
        f"CASE WHEN ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
        f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
        f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$."
        f"{field}"
        f"')) COLLATE utf8mb4_0900_bin)) END)='string') AND REGEXP_LIKE("
        f"{value}"
        f", '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') THEN "
        f"{value}"
        f" END"
    )


def identity_facts(connection, kinds, field, identity, *, first, limit=2):
    parameters = {f"kind{i}": kind for i, kind in enumerate(kinds)}
    placeholders = ",".join("%(" + key + ")s" for key in parameters)
    order = "ASC" if first else "DESC"
    match = _correlation(field).replace(f"%({field})s", "%(identity)s")
    return tuple(
        _event(record)
        for record in rows(
            connection,
            (
                f"SELECT * FROM events WHERE event_type IN ("
                f"{placeholders}"
                f") AND "
                f"{match}"
                f" ORDER BY sequence "
                f"{order}"
                f" LIMIT %(limit)s"
            ),
            parameters | {"identity": identity, "limit": limit},
        )
    )
