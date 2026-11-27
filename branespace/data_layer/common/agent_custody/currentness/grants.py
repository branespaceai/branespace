"""Bounded exact grant sets, using each adapter's existing canonical decoder."""

from importlib import import_module

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.ports.tools.currentness import FunctionToolGrantFacts

# Chunking preserves every requested selector while staying below native column
# and parameter limits. This is a statement-size bound, never a grant-set cap.
_GRANTS_PER_STATEMENT = 16


def acquire_grants(session, selectors, *, dialect):
    session.require_coherent_read()
    result = []
    for offset in range(0, len(selectors), _GRANTS_PER_STATEMENT):
        selected = selectors[offset : offset + _GRANTS_PER_STATEMENT]
        query, parameters = statement(
            grant_query_parts(selected, dialect=dialect),
            dialect=dialect,
            maximum_rows=len(selected),
        )
        rows = _read(session._connection, query, parameters, dialect=dialect, bound=len(selected))
        result.extend(decode_grant_records(selected, rows, dialect=dialect))
    return tuple(result)


def _native(dialect):
    return import_module(
        "branespace.data_layer.sqlite.governance.permissions.scoped_store"
        if dialect == "sqlite"
        else f"branespace.data_layer.{dialect}.governance.permissions.scoped"
    )


def grant_query_parts(selectors, *, dialect):
    """One bounded chunk of the same exact grant selectors; no native calls."""
    if len(selectors) > _GRANTS_PER_STATEMENT:
        raise ValueError("Scoped grant query exceeds its native statement bound.")
    module = _native(dialect)
    parts = []
    for index, selector in enumerate(selectors):
        prefix = f"currentness_grant_{index}_"
        ctes, keys, fields, joins, parameters = module.current_grant_query_parts(selector)
        keys = [
            key.replace(
                "SELECT 'operation_grant','1',NULL",
                "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
            )
            for key in keys
        ]
        parts.append(
            (
                *(
                    [value.replace("operation_", prefix) for value in group]
                    for group in (ctes, keys, fields, joins)
                ),
                {key.replace("operation_", prefix): value for key, value in parameters.items()},
            )
        )
    return tuple(parts)


def decode_grant_records(selectors, rows, *, dialect):
    """Keep canonical grant decoding independent of the operation's query plan."""
    module = _native(dialect)
    result = []
    expected = {f"currentness_grant_{i}_grant" for i in range(len(selectors))}
    if {row["record_role"] for row in rows} != expected or len(rows) != len(selectors):
        raise ValueError("Selected Run scoped-grant facts are missing or ambiguous.")
    by_role = {row["record_role"]: row for row in rows}
    for index, selector in enumerate(selectors):
        prefix = f"currentness_grant_{index}_"
        source = by_role[prefix + "grant"]
        row = {
            "record_role": "operation_grant",
            "record_key": source["record_key"],
            "record_position": source["record_position"],
        }
        row.update(
            {
                key.replace(prefix, "operation_", 1): value
                for key, value in source.items()
                if key.startswith(prefix)
            }
        )
        record, revision = module.decode_current_grant_records((row,), selector)
        result.append(FunctionToolGrantFacts(selector, record, revision))
    return tuple(result)
