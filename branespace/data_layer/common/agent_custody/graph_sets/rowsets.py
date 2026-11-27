"""Native inert selector rowsets and lossless graph-row packing.

Packing removes repeated wire rows, not graph facts or validation. SQL names
come only from the closed adapter programs; every value uses a bound parameter.
"""

import json
from functools import lru_cache
from importlib import import_module

from branespace.kernel.domain.substrate.branes import BraneValidationError


def oracle_json_parameter(name, value):
    """Compose JSON from bounded value binds without a temporary LOB handle."""
    # ASCII JSON preserves Unicode values while making each chunk's byte and
    # character bounds identical. Concatenate before JSON parsing, so a chunk
    # boundary inside an escape or surrogate pair cannot change the value.
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    if len(encoded) <= 4000:
        return ":" + name, {name: encoded}
    parameters = {
        f"{name}_{index}": encoded[offset : offset + 4000]
        for index, offset in enumerate(range(0, len(encoded), 4000))
    }
    binds = tuple(":" + key for key in parameters)
    return "TO_CLOB(" + binds[0] + ")" + "".join("||" + bind for bind in binds[1:]), parameters


def selector_table(name, rows, fields, *, dialect):
    parameter = "rel_set_" + name + "_json"
    parameters = (
        {}
        if dialect == "oracle"
        else {parameter: json.dumps(rows, ensure_ascii=False, separators=(",", ":"))}
    )
    numeric = {"selector_index", "maximum_rows", "match_count", "position"}
    if dialect == "sqlite":
        materialized = "MATERIALIZED " if name == "expected" else ""
        query = (
            materialized
            + "(SELECT "
            + ",".join(f"json_extract(value,'$[{i}]') AS {field}" for i, field in enumerate(fields))
            + f" FROM json_each(:{parameter}))"
        )
    elif dialect == "postgresql":
        query = (
            "(SELECT "
            + ",".join(
                f"(value->>{i})"
                + ("::bigint" if field in numeric else ' COLLATE "C"')
                + f" AS {field}"
                for i, field in enumerate(fields)
            )
            + f" FROM jsonb_array_elements(%({parameter})s::jsonb))"
        )
    elif dialect in ("oracle", "mysql"):
        if dialect == "oracle":
            bind, parameters = oracle_json_parameter(parameter, rows)
        else:
            bind = f"%({parameter})s"
        number, text = (
            ("NUMBER", "VARCHAR2(4000)") if dialect == "oracle" else ("BIGINT", "VARCHAR(4096)")
        )
        columns = ",".join(
            f"{field} {number if field in numeric else text} PATH '$[{i}]' ERROR ON ERROR"
            for i, field in enumerate(fields)
        )
        query = f"(SELECT * FROM JSON_TABLE({bind}, '$[*]' COLUMNS ({columns})) selectors)"
    else:
        columns = ",".join(
            f"{field} {'BIGINT' if field in numeric else 'NVARCHAR(4000)'} '$[{i}]'"
            for i, field in enumerate(fields)
        )
        query = f"(SELECT * FROM OPENJSON(%({parameter})s) WITH ({columns}))"
    return "rel_set_" + name + " AS " + query, parameters


def oracle_packed_array(fields):
    """Aggregate a selected Oracle rowset once, keeping JSON text opaque."""
    # IS JSON columns carry an implicit FORMAT JSON annotation in Oracle.
    # A string expression preserves the original bytes, including duplicate
    # keys, for the ordinary canonical decoder after unpacking the row.
    fields = tuple(
        (key, f"SUBSTR({value},1)" if key.endswith("payload_json") else value)
        for key, value in fields
    )
    item = (
        "JSON_OBJECT("
        + ",".join(f"'{key}' VALUE {value}" for key, value in fields)
        + " RETURNING CLOB)"
    )
    return "JSON_ARRAYAGG(" + item + " RETURNING CLOB)"


def packed_array(fields, *, dialect):
    """Group a native rowset once without a correlated read of that same set."""
    if dialect == "oracle":
        return oracle_packed_array(fields)
    object_name, array_name = {
        "sqlite": ("json_object", "json_group_array"),
        "postgresql": ("json_build_object", "json_agg"),
        "mysql": ("JSON_OBJECT", "JSON_ARRAYAGG"),
    }[dialect]
    item = object_name + "(" + ",".join(f"'{key}',{value}" for key, value in fields) + ")"
    return array_name + "(" + item + ")"


def packed_rows(fields, source, predicate, *, dialect):
    if dialect == "sqlserver":
        return (
            "(SELECT "
            + ",".join(f"{value} AS {key}" for key, value in fields)
            + (f" FROM {source} WHERE {predicate} FOR JSON PATH, INCLUDE_NULL_VALUES)")
        )
    return f"(SELECT {packed_array(fields, dialect=dialect)} FROM {source} WHERE {predicate})"


def unpack(value):
    if value is None:
        return []
    value = json.loads(value) if isinstance(value, str | bytes) else value
    if type(value) is not list or any(type(item) is not dict for item in value):
        raise BraneValidationError("Packed relation facts are invalid.")
    return value


@lru_cache(maxsize=5)
def event_decoder(dialect):
    """Bulk reads decode their already acquired bytes once, without an LRU copy.

    Only decoder functions are retained. No event, payload or decision survives
    the caller's set acquisition. Scalar readers keep their existing behavior.
    """
    module = import_module(
        f"branespace.data_layer.{dialect}.substrate.events"
        + (".store" if dialect == "sqlite" else "")
    )
    return getattr(
        module,
        "_decode_event_row"
        if dialect == "sqlite"
        else "_decode_event_record"
        if dialect == "oracle"
        else "_event",
    )
