"""One bounded native query for the selected Job, Run, delegation and Move prefix."""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.transactions.phase import StorageObservationPhase, read_observed_record
from branespace.data_layer.transactions.query_parts import cursor_records, statement
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.agents.sequential_run_delegations import SequentialRunMovePrefixSummary
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_FIELDS = {
    "job": ("id", "job_type", "state", "payload_json", "created_at", "updated_at"),
    "run": ("id", "job_id", "state", "created_at", "updated_at"),
    "move": (
        "id", "run_id", "sequence", "move_type", "state", "payload_json", "created_at", "updated_at",
    ),
    "delegation": (
        "schema_id", "schema_version", "delegation_id", "challenge_id", "invocation_id", "job_id",
        "run_id", "delegation_scope_json", "delegation_scope_digest", "state", "revision",
        "allowance_reserved", "next_allowance_ordinal", "active_operation_id", "state_changed_at",
        "terminal_at", "terminal_reason",
    ),
    "prefix": ("delegation_id", "run_id", "move_count", "last_move_id", "last_move_state"),
}


def _parts(request, dialect, *, include_moves=True):
    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    def bind(name):
        return ":" + name if dialect in ("sqlite", "oracle") else f"%({name})s"

    selectors = (
        ("job", "jobs", "id", "job_id", request.job_id),
        ("run", "runs", "id", "run_id", request.run_id),
        ("delegation", "agent_run_sequential_delegations", "delegation_id", "delegation_id",
         request.delegation_id),
    )
    if include_moves:
        selectors += (
            ("prefix", "agent_run_sequential_move_prefixes", "run_id", "prefix_run_id", request.run_id),
            ("move", "moves", "run_id", "moves_run_id", request.run_id),
        )
    result = []
    for kind, source, key, selector, value in selectors:
        name, parameter = "currentness_" + kind, "currentness_" + selector
        parameters = {parameter: value}
        query = "SELECT * FROM " + table(source) + " WHERE " + key + "=" + bind(parameter)
        if kind == "move":
            query += " ORDER BY sequence"
            if dialect == "sqlserver":
                query += f" OFFSET 0 ROWS FETCH NEXT {request.prefix_read_limit} ROWS ONLY"
            elif dialect == "oracle":
                query += " FETCH FIRST :currentness_move_limit ROWS ONLY"
                parameters["currentness_move_limit"] = request.prefix_read_limit
            else:
                query += f" LIMIT {request.prefix_read_limit}"
        identity = "id" if kind in ("job", "run", "move") else key
        position = "sequence" if kind == "move" else "0"
        result.append((
            [name + " AS (" + query + ")"],
            [f"SELECT '{name}' AS record_role,{identity} AS record_key,"
             f"{position} AS record_position FROM {name}"],
            [f"v.{field} AS {name}_{field}" for field in _FIELDS[kind]],
            [f"LEFT JOIN {name} v ON k.record_role='{name}' AND v.{identity}=k.record_key"],
            parameters,
        ))
    # SQLite/PostgreSQL/MySQL compose owners in one SELECT and require distinct
    # aliases. Oracle/SQL Server keep independent owner branches for native LOBs.
    return tuple(
        (ctes, keys, [field.replace("v.", f"p{i}.") for field in fields],
         [join.replace(" v ", f" p{i} ").replace("v.", f"p{i}.") for join in joins], parameters)
        for i, (ctes, keys, fields, joins, parameters) in enumerate(result)
    )


def _read(connection, query, parameters, *, dialect, bound):
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(query, parameters)) as cursor:
            result = cursor_records(cursor, bound + 1)
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        options = {} if dialect != "oracle" else {"clob_parameters": tuple(
            key for key, value in parameters.items()
            if type(value) is str and len(value.encode("utf-8")) > 4000
        )}
        with closing(native.iter_rows(connection, query, parameters, **options)) as rows:
            records = []
            for row in rows:
                records.append(row)
                if len(records) > bound:
                    break
            result = tuple(records)
    if len(result) > bound:
        raise TransactionScopeError("Selected Run facts exceed the captured prefix bound.")
    return result


def read_runtime_parents(store, job_id, run_id, *, dialect, readers, decode_job, decode_run):
    if ((getattr(store.get_job, "__func__", None), getattr(store.get_run, "__func__", None)) != readers
            or store.get_job.__self__ is not store or store.get_run.__self__ is not store):
        return NotImplemented
    if dialect in {"sqlite", "postgresql", "oracle"}:
        from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import for_reader

        if for_reader(store) is not None:
            # The enclosing native command owns preloaded rows and its own lifetime checks.
            return NotImplemented
    bind = (lambda name: ":" + name) if dialect in {"sqlite", "oracle"} else (lambda name: f"%({name})s")
    jobs, runs = ("[__core__].[jobs]", "[__core__].[runs]") if dialect == "sqlserver" else ("jobs", "runs")
    anchor = "SELECT 1 AS anchor FROM dual" if dialect == "oracle" else "SELECT 1 AS anchor"
    fields = [f"{kind}.{field} AS {kind}_{field}" for kind in ("job", "run") for field in _FIELDS[kind]]
    query = (f"SELECT {','.join(fields)} FROM ({anchor}) k "
             f"LEFT JOIN {jobs} job ON job.id={bind('job_id')} "
             f"LEFT JOIN {runs} run ON run.id={bind('run_id')}")
    rows = _read(store._connection, query, {"job_id": job_id, "run_id": run_id}, dialect=dialect, bound=1)
    if len(rows) != 1:
        raise TransactionScopeError("Runtime parent identities are ambiguous.")
    row = rows[0]
    return tuple(None if row[kind + "_id"] is None else decode({
        field: row[f"{kind}_{field}"] for field in _FIELDS[kind]
    }) for kind, decode in (("job", decode_job), ("run", decode_run)))


def single_move_rows(store, job_id, *, dialect, original, decoders):
    """Fetch at most two paths. Ambiguous or malformed rows keep their original diagnostics."""
    from hashlib import sha256

    from branespace.kernel.domain.extensions.runtime import RuntimeValidationError
    from branespace.kernel.ports.extensions.runtime import SingleMoveRows

    for name, method in original:
        bound = getattr(store, name)
        if getattr(bound, "__func__", None) is not method or bound.__self__ is not store:
            return NotImplemented
    if dialect in {"sqlite", "oracle", "postgresql"}:
        from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import for_reader

        if for_reader(store) is not None:
            return NotImplemented
    from branespace.data_layer.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    table = native.table
    aliases = (("job", "j"), ("run", "r"), ("move", "m"))
    fields = [f"{alias}.{field} AS {kind}_{field}" for kind, alias in aliases for field in _FIELDS[kind]]
    keyed_types = dialect in {"mysql", "sqlserver", "oracle"}
    if keyed_types:
        fields.append("j.job_type_key AS indexed_type")
    correlated = table("agent_job_invocations")
    fields.extend(("a.invocation_id AS indexed_invocation", "CASE WHEN EXISTS (SELECT 1 FROM "
                   + correlated + " other WHERE other.job_id<>j.id AND (other.invocation_id=a.invocation_id "
                   "OR other.invocation_id='?')) THEN 0 ELSE 1 END AS single_candidate"))
    query = (("SELECT TOP (2) " if dialect == "sqlserver" else "SELECT ") + ",".join(fields)
             + f" FROM {table('jobs')} j LEFT JOIN {table('runs')} r ON r.job_id=j.id "
             + f"LEFT JOIN {table('moves')} m ON m.run_id=r.id LEFT JOIN {correlated} a ON a.job_id=j.id "
             + f"WHERE j.id={native.bind('job_id')}"
             + (" FETCH FIRST 2 ROWS ONLY" if dialect == "oracle" else "" if dialect == "sqlserver" else " LIMIT 2"))
    records = _read(store._connection, query, {"job_id": job_id}, dialect=dialect, bound=2)
    if not records:
        return SingleMoveRows(None, None, None, None)
    if len(records) != 1:
        return NotImplemented
    row = records[0]
    try:
        job, run, move = (None if row[kind + "_id"] is None else decode({
            field: row[kind + "_" + field] for field in _FIELDS[kind]
        }) for (kind, _), decode in zip(aliases, decoders, strict=True))
    except (RuntimeValidationError, ValueError, TypeError, RecursionError):
        return NotImplemented
    index_matches = (not keyed_types or row["indexed_type"] == sha256(job.job_type.encode("utf-8")).digest())
    invocation = row["indexed_invocation"] if index_matches and row["single_candidate"] == 1 else None
    return SingleMoveRows(job, run, move, invocation)


def acquire_parents(session, request, *, dialect):
    return _acquire_parents(session, request, dialect=dialect, include_moves=True)


def acquire_invocation_parents(session, request, *, dialect):
    return _acquire_parents(session, request, dialect=dialect, include_moves=False)[:3]


def _acquire_parents(session, request, *, dialect, include_moves):
    session.require_coherent_read()
    def acquire():
        bound = request.prefix_read_limit + 4 if include_moves else 3
        query, parameters = statement(
            _parts(request, dialect, include_moves=include_moves), dialect=dialect, maximum_rows=bound,
        )
        records = _read(session._connection, query, parameters, dialect=dialect, bound=bound)
        return decode_parents(records, request, dialect=dialect, include_moves=include_moves)
    # Closed model-start fragments have their own native witness and read
    # contract. Ordinary writer getters also keep their original fresh read;
    # a local mutation witness does not prove foreign-write absence there.
    # Only the admitted read snapshot owns this observation cache.
    return (read_observed_record(session.runtime, participant="runtime", key=(
        "parent_facts", dialect, include_moves, request.job_id, request.run_id,
        request.delegation_id, request.prefix_read_limit if include_moves else None,
    ), read=acquire) if (type(session.transactions._storage_phase) is StorageObservationPhase
                        and session.transactions._scope is None)
        else acquire())


def decode_parents(records, request, *, dialect, include_moves):
    """Use the same native decoders for standalone and composed acquisitions."""
    grouped = {kind: [] for kind in _FIELDS}
    for record in records:
        kind = record["record_role"].removeprefix("currentness_")
        if kind not in grouped:
            raise TransactionScopeError("Selected Run facts have an unexpected owner.")
        value = {field: record[f"currentness_{kind}_{field}"] for field in _FIELDS[kind]}
        key = value["id" if kind in ("job", "run", "move") else (
            "delegation_id" if kind == "delegation" else "run_id"
        )]
        if record["record_key"] != key or record["record_position"] != (
            value["sequence"] if kind == "move" else 0
        ):
            raise TransactionScopeError("Selected Run facts have inconsistent coordinates.")
        grouped[kind].append(value)
    if any(len(grouped[kind]) > 1 for kind in ("job", "run", "delegation", "prefix")):
        raise TransactionScopeError("Selected Run facts have ambiguous parents.")
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.agents.delegations.store import _record_from_row
        from branespace.data_layer.sqlite.extensions.runtime.store import (
            job_from_row,
            move_from_row,
            run_from_row,
        )
    else:
        runtime = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")
        delegations = import_module(f"branespace.data_layer.{dialect}.sequential.delegations")
        job_from_row, run_from_row, move_from_row = runtime._job, runtime._run, runtime._move
        _record_from_row = delegations._record_from_row
    decoded = {
        kind: None if not grouped[kind] else decode(grouped[kind][0])
        for kind, decode in (
            ("job", job_from_row), ("run", run_from_row), ("delegation", _record_from_row),
        )
    }
    moves = tuple(move_from_row(row) for row in sorted(grouped["move"], key=lambda row: row["sequence"]))
    if include_moves and len(moves) > request.prefix_read_limit:
        raise TransactionScopeError("Selected Run Move prefix is unbounded.")
    prefix = None
    if grouped["prefix"]:
        row = grouped["prefix"][0]
        state = row["last_move_state"]
        prefix = SequentialRunMovePrefixSummary(
            **{**row, "last_move_state": None if state is None else MoveState(state)}
        )
    return decoded["job"], decoded["run"], decoded["delegation"], moves, prefix


def acquire_model_prefix(session, request, *, dialect):
    """Keep the complete canonical prefix while the claim owns its parent rows."""
    session.require_coherent_read()
    bound = request.prefix_read_limit + 1
    query, parameters = statement(_parts(request, dialect, include_moves=True)[3:],
                                  dialect=dialect, maximum_rows=bound)
    records = _read(session._connection, query, parameters, dialect=dialect, bound=bound)
    return decode_parents(records, request, dialect=dialect, include_moves=True)[3:]
