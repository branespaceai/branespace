"""SQLServer identity lookups preserve typed, complete keys and canonical ordering."""

import re

from branespace.data_layer.sqlserver.database.statements import rows
from branespace.data_layer.sqlserver.substrate.events import _correlation, _event


def _path(field):
    # Adapter-owned dotted paths name nested objects, not literal dotted keys.
    if re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*", field) is None:
        raise ValueError("Unsupported native identity path.")
    parent, _, key = field.rpartition(".")
    return "$" + ("." + parent if parent else ""), key


def identity_match(field: str, parameter: str | None = None) -> str:
    parent, key = _path(field)
    return (
        f"([__core__].core_json_type(payload_json,N'{parent}',N'{key}')=1 AND "
        f"CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'{parent}',N'{key}',N'1'))"
        f"=CONVERT(varbinary(max),%({parameter or field})s))"
    )


def identity_key(field: str) -> str:
    # Inventories retain malformed canonical identities as NULL for validation.
    # SQLServer's default JSON scalar conversion must not turn numbers into strings
    # or silently truncate an overlong identity to a valid UUID prefix.
    parent, key = _path(field)
    value = f"[__core__].core_json_scalar(payload_json,N'{parent}',N'{key}',N'1')"
    return (
        f"CASE WHEN (LEN({value}+N'#')-1)=36 AND REGEXP_LIKE({value}, "
        f"'^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$', 'c') "
        f"THEN {value} END"
    )


def identity_facts(connection, kinds, field, identity, *, first, limit=2):
    parameters = {f"kind{i}": kind for i, kind in enumerate(kinds)}
    placeholders = ",".join(f"%({key})s" for key in parameters)
    order = "ASC" if first else "DESC"
    # Nested paths keep their original typed predicate; execution keys use the
    # same indexed locator as the event-window reader.
    match = (
        identity_match(field, "identity")
        if "." in field
        else _correlation(field).replace(f"%({field})s", "%(identity)s")
    )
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
                f" OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"
            ),
            parameters | {"identity": identity, "limit": limit},
        )
    )
