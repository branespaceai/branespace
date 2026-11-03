"""Compose original finite native owner queries for one cold planning read.

Each payload retains its existing pure decoder and native selector. Oracle and
SQL Server use query_parts' independent owner branches, not a shared join graph.
"""

import re
from dataclasses import dataclass
from importlib import import_module

from branespace.data_layer.relevance.current.components import CurrentComponents
from branespace.data_layer.transactions.fact_readers import (
    MAX_FACT_ROWS,
    decode_runtime_authority_records,
    runtime_authority_payload_parts,
)
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

_ACTIVATION_COLUMNS = (
    "plugin_id", "name", "version", "state", "source_root", "manifest_path",
    "installed_at", "updated_at", "activation_event_id", "activation_event_sequence",
    "activation_projection_complete",
    *("activation_e_" + name for name in (
        "sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at",
    )),
)
_PROMOTED_FIELDS = (
    "source_authority_id", "source_corpus_id", "source_plugin_id", "provider_id", "provider_plugin_id",
)


@dataclass(frozen=True, slots=True)
class _PlanningCoordinationSelector:
    """Private native row selectors, never an operation or permission request.

    Common authority already acquires the exact maintenance grant; the operation
    owner's independent payload only supplies coordination, Job and abandonment.
    """

    record: RelevanceHostProjectionCoordinationRecord
    mode: str
    grant: None = None


def _owner_part(sql, parameters, *, role, columns, dialect):
    # One scalar owner key preserves all payload rows and duplicate evidence.
    # In particular, a native CLOB plugin ID never enters a UNION key.
    null = "CAST(NULL AS bigint)" if dialect == "postgresql" else "NULL"
    scalar_from = " FROM dual" if dialect == "oracle" else ""
    return (
        [role + " AS (" + sql + ")"],
        [f"SELECT '{role}' AS record_role,'1' AS record_key,{null} AS record_position{scalar_from}"],
        [f"{role}.{name} AS {role}_{name}" for name in columns],
        [f"LEFT JOIN {role} ON k.record_role='{role}'"],
        parameters,
    )


def _owner_rows(records, *, role, columns, primary):
    rows = [
        {name: row[role + "_" + name] for name in columns}
        for row in records if row["record_role"] == role
    ]
    if not rows:
        raise ValueError("Planning owner evidence is missing.")
    if any(row[primary] is None for row in rows):
        if len(rows) != 1 or any(value is not None for value in rows[0].values()):
            raise ValueError("Planning owner absence is contradictory.")
        return ()
    return tuple(rows)


def _promoted_parameters(sql, parameters, *, dialect):
    names = tuple("planning_promoted_" + field for field in _PROMOTED_FIELDS)
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else (
        lambda name: "%(" + name + ")s"
    )
    if dialect in ("sqlite", "postgresql"):
        token = r"\?" if dialect == "sqlite" else "%s"
        selected = iter(names)
        sql = re.sub(token, lambda _: bind(next(selected)), sql)
        values = dict(zip(names, parameters, strict=True))
    else:
        values = {}
        for index, name in enumerate(names, 1):
            old = ":" + str(index) + r"\b" if dialect == "oracle" else r"%\(" + str(index) + r"\)s"
            sql = re.sub(old, lambda _, name=name: bind(name), sql)
            values[name] = parameters[str(index)]
    return sql, values


def acquire_fixed_payload(session, request, *, dialect):
    """Read the cold fixed set; the original admitted snapshot remains its owner."""
    session.require_coherent_read()
    session._require_read_participants()
    components = CurrentComponents(dialect, facts=getattr(session, "_fact_components", None))
    prefix = f"branespace.data_layer.{dialect}."
    lifecycle = import_module(prefix + (
        "extensions.plugins.store" if dialect == "sqlite" else "extensions.plugins"
    ))
    bases = import_module(prefix + (
        "relevance.projections._bases" if dialect == "sqlite" else "relevance.projection_bases"
    ))
    projection = import_module(prefix + (
        "relevance.projections._records" if dialect == "sqlite" else "relevance.projection_records"
    ))
    activation_columns = _ACTIVATION_COLUMNS + (
        ("plugin_key",) if dialect in ("mysql", "oracle", "sqlserver") else ()
    )
    activation_sql, activation_parameters = lifecycle.activation_facts_query(
        plugin_ids=request.activation_plugin_ids,
    )
    projection_columns = tuple(name.strip() for name in projection.COLUMNS.split(","))
    promoted_sql, promoted_parameters = _promoted_parameters(*bases.promoted_source_query(**{
        name: request.record.authorization.payload[name] for name in _PROMOTED_FIELDS
    }), dialect=dialect)
    selector = _PlanningCoordinationSelector(
        request.record,
        "abandon_generation" if request.operation is not None
        and request.operation.mode == "abandon_generation" else "planning",
    )
    parts = (
        components.operation_parts(selector),
        _owner_part(activation_sql, activation_parameters, role="planning_activation",
                    columns=activation_columns, dialect=dialect),
        _owner_part(promoted_sql, promoted_parameters, role="planning_promoted",
                    columns=projection_columns, dialect=dialect),
        *runtime_authority_payload_parts(request.authority, components=components),
    )
    # Match the shared authority owner's finite native payload bound.
    chunks = [parts[offset:offset + 16] for offset in range(0, len(parts), 16)]
    records, observations = [], []
    for index, cursor in enumerate(request.authority.runtime_cursors):
        if components.storage_acquire is not None:
            admission = components.storage_acquire(
                read=lambda sql, values: components.read(session._connection, sql, values),
                expected_history=request.history, cursor=cursor,
            )
        else:
            selected = chunks[0] if index == 0 else ()
            sql, values = statement((
                components.storage_parts(expected_history=request.history, cursor=cursor), *selected,
            ), dialect=dialect, maximum_rows=MAX_FACT_ROWS)
            rows = components.read(session._connection, sql, values)
            admission = [row for row in rows if row["record_role"].startswith("storage_")]
            records.extend(row for row in rows if not row["record_role"].startswith("storage_"))
        observations.append(components.storage_decode(
            admission, expected_identity=request.history.identity,
            expected_revision=session._expected_revision, expected_history=request.history,
            cursor=cursor,
        ))
    for chunk in chunks[0 if dialect == "oracle" else 1:]:
        sql, values = statement(chunk, dialect=dialect, maximum_rows=MAX_FACT_ROWS)
        records.extend(components.read(session._connection, sql, values))
    operation = components.operation_decode(
        [row for row in records if row["record_role"].startswith("operation_")], selector,
    )
    activations = lifecycle.decode_activation_facts(_owner_rows(
        records, role="planning_activation", columns=activation_columns, primary="plugin_id",
    ), plugin_ids=request.activation_plugin_ids)
    promoted = _owner_rows(
        records, role="planning_promoted", columns=projection_columns, primary="job_id",
    )
    if len(promoted) > 1:
        raise ValueError("Promoted planning owner is ambiguous.")
    authority = decode_runtime_authority_records(
        request.authority,
        [row for row in records if not row["record_role"].startswith(("operation_", "planning_"))],
        observations, components=components,
    )
    session.require_coherent_read()
    session._require_read_participants()
    return authority, activations, operation, (
        None if not promoted else projection.record_from_row(promoted[0])
    )
