"""One bounded native query for the selected Job, Run, delegation and Move prefix."""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    read_observed_record,
)
from branespace.data_layer.common.transactions.query_parts import cursor_records, statement
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.agents.sequential_run_delegations import SequentialRunMovePrefixSummary
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_FIELDS = {
    "job": ("id", "job_type", "state", "payload_json", "created_at", "updated_at"),
    "run": ("id", "job_id", "state", "created_at", "updated_at"),
    "move": (
        "id",
        "run_id",
        "sequence",
        "move_type",
        "state",
        "payload_json",
        "created_at",
        "updated_at",
    ),
    "delegation": (
        "schema_id",
        "schema_version",
        "delegation_id",
        "challenge_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_scope_json",
        "delegation_scope_digest",
        "state",
        "revision",
        "allowance_reserved",
        "next_allowance_ordinal",
        "active_operation_id",
        "state_changed_at",
        "terminal_at",
        "terminal_reason",
    ),
    "prefix": ("delegation_id", "run_id", "move_count", "last_move_id", "last_move_state"),
}


def _parts(request, dialect, *, include_moves=True, prefix_limit=None):
    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    def bind(name):
        return ":" + name if dialect in ("sqlite", "oracle") else f"%({name})s"

    selectors = (
        ("job", "jobs", "id", "job_id", request.job_id),
        ("run", "runs", "id", "run_id", request.run_id),
        (
            "delegation",
            "agent_run_sequential_delegations",
            "delegation_id",
            "delegation_id",
            request.delegation_id,
        ),
    )
    if include_moves:
        selectors += (
            (
                "prefix",
                "agent_run_sequential_move_prefixes",
                "run_id",
                "prefix_run_id",
                request.run_id,
            ),
            ("move", "moves", "run_id", "moves_run_id", request.run_id),
        )
    result = []
    for kind, source, key, selector, value in selectors:
        name, parameter = "currentness_" + kind, "currentness_" + selector
        parameters = {parameter: value}
        query = "SELECT * FROM " + table(source) + " WHERE " + key + "=" + bind(parameter)
        if kind == "move":
            limit = prefix_limit or request.prefix_read_limit
            query += " ORDER BY sequence"
            if dialect == "sqlserver":
                query += f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
            elif dialect == "oracle":
                query += " FETCH FIRST :currentness_move_limit ROWS ONLY"
                parameters["currentness_move_limit"] = limit
            else:
                query += f" LIMIT {limit}"
        identity = "id" if kind in ("job", "run", "move") else key
        position = "sequence" if kind == "move" else "0"
        result.append(
            (
                [name + " AS (" + query + ")"],
                [
                    f"SELECT '{name}' AS record_role,{identity} AS record_key,"
                    f"{position} AS record_position FROM {name}"
                ],
                [f"v.{field} AS {name}_{field}" for field in _FIELDS[kind]],
                [f"LEFT JOIN {name} v ON k.record_role='{name}' AND v.{identity}=k.record_key"],
                parameters,
            )
        )
    # SQLite/PostgreSQL/MySQL compose owners in one SELECT and require distinct
    # aliases. Oracle/SQL Server keep independent owner branches for native LOBs.
    return tuple(
        (
            ctes,
            keys,
            [field.replace("v.", f"p{i}.") for field in fields],
            [join.replace(" v ", f" p{i} ").replace("v.", f"p{i}.") for join in joins],
            parameters,
        )
        for i, (ctes, keys, fields, joins, parameters) in enumerate(result)
    )


def _read(connection, query, parameters, *, dialect, bound):
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(query, parameters)) as cursor:
            result = cursor_records(cursor, bound + 1)
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        options = (
            {}
            if dialect != "oracle"
            else {
                "clob_parameters": tuple(
                    key
                    for key, value in parameters.items()
                    if type(value) is str and len(value.encode("utf-8")) > 4000
                )
            }
        )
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


def _runtime_parent_pair(store, job_id, run_id, read):
    """Share the two selected raw rows only within this protected storage phase."""
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.runtime is not store
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
    ):
        return read()
    return read_observed_record(
        store, participant="runtime", key=("parent_pair", job_id, run_id), read=read
    )


def observe_runtime_parents(session, request, records):
    """Publish original SQL fields from an invocation graph to the ordinary runtime reader."""
    values = {"job": None, "run": None}
    for row in records:
        kind = row["record_role"].removeprefix("currentness_")
        if kind in values:
            values[kind] = {name: row[f"currentness_{kind}_{name}"] for name in _FIELDS[kind]}
    pair = values["job"], values["run"]
    current = _runtime_parent_pair(session.runtime, request.job_id, request.run_id, lambda: pair)
    if current != pair:
        raise TransactionScopeError("Invocation and runtime parent rows disagree.")


def invocation_move_part(request, dialect):
    return _parts(request, dialect, prefix_limit=65)[-1]


def invocation_move_rows(records):
    return tuple(
        {
            name: row[name]
            for name in (
                "record_role",
                "record_key",
                "record_position",
                *("currentness_move_" + field for field in _FIELDS["move"]),
            )
        }
        for row in records
        if row["record_role"] == "currentness_move"
    )


def read_runtime_parents(
    store,
    job_id,
    run_id,
    *,
    dialect,
    readers,
    decode_job,
    decode_run,
    move_ids=(),
    prefix_limit=None,
    decode_move=None,
    move_readers=None,
):
    if (
        (getattr(store.get_job, "__func__", None), getattr(store.get_run, "__func__", None))
        != readers
        or store.get_job.__self__ is not store
        or store.get_run.__self__ is not store
    ):
        return NotImplemented
    if dialect in {"sqlite", "postgresql", "oracle"}:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            for_reader,
        )

        if for_reader(store) is not None:
            # The enclosing native command owns preloaded rows and its own lifetime checks.
            return NotImplemented
    if move_readers is not None:
        if any(
            getattr(getattr(store, name), "__func__", None) is not original
            for name, original in move_readers
        ):
            return NotImplemented
        if prefix_limit is None:
            if (
                type(move_ids) is not tuple
                or not 1 <= len(move_ids) <= 2
                or any(type(identity) is not str for identity in move_ids)
            ):
                return NotImplemented
        elif type(prefix_limit) is not int or not 1 <= prefix_limit <= 257 or move_ids:
            return NotImplemented
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    entries = [
        ("job", "jobs", "job", "job_id", job_id, decode_job),
        ("run", "runs", "run", "run_id", run_id, decode_run),
    ]
    entries.extend(
        ("move", "moves", f"m{i}", f"move_{i}", value, decode_move)
        for i, value in enumerate(move_ids)
    )
    anchor = "SELECT 1 AS anchor FROM dual" if dialect == "oracle" else "SELECT 1 AS anchor"
    fields = [
        f"{alias}.{field} AS {alias}_{field}"
        for kind, _, alias, _, _, _ in entries
        for field in _FIELDS[kind]
    ]
    joins = [
        f"LEFT JOIN {native.table(table)} {alias} ON {alias}.id={native.bind(key)}"
        for _, table, alias, key, _, _ in entries
    ]
    values = {key: value for _, _, _, key, value, _ in entries}
    prefix = ""
    if prefix_limit is not None:
        limit = (
            f" OFFSET 0 ROWS FETCH NEXT {prefix_limit} ROWS ONLY"
            if dialect == "sqlserver"
            else f" FETCH FIRST {prefix_limit} ROWS ONLY"
            if dialect == "oracle"
            else f" LIMIT {prefix_limit}"
        )
        prefix = (
            f"WITH receipt_moves AS (SELECT * FROM {native.table('moves')} "
            f"WHERE run_id={native.bind('run_id')} ORDER BY sequence{limit}) "
        )
        joins.append("LEFT JOIN receipt_moves m ON 1=1")
        fields.extend(f"m.{name} AS move_{name}" for name in _FIELDS["move"])
    query = prefix + f"SELECT {','.join(fields)} FROM ({anchor}) k " + " ".join(joins)
    if move_readers is None:

        def read_pair():
            rows = _read(store._connection, query, values, dialect=dialect, bound=1)
            if len(rows) != 1:
                raise TransactionScopeError("Runtime parent identities are ambiguous.")
            row = rows[0]
            return tuple(
                None
                if row[kind + "_id"] is None
                else {name: row[f"{kind}_{name}"] for name in _FIELDS[kind]}
                for kind in ("job", "run")
            )

        job, run = _runtime_parent_pair(store, job_id, run_id, read_pair)
        return None if job is None else decode_job(job), None if run is None else decode_run(run)
    if prefix_limit is not None:
        query += " ORDER BY m.sequence"
    rows = _read(store._connection, query, values, dialect=dialect, bound=prefix_limit or 1)
    if not rows or prefix_limit is None and len(rows) != 1:
        raise TransactionScopeError("Runtime parent identities are ambiguous.")
    row = rows[0]
    decoded = tuple(
        None
        if row[alias + "_id"] is None
        else decode({field: row[f"{alias}_{field}"] for field in _FIELDS[kind]})
        for kind, _, alias, _, _, decode in entries
    )
    if prefix_limit is not None:
        moves = tuple(
            decode_move({name: item["move_" + name] for name in _FIELDS["move"]})
            for item in rows
            if item["move_id"] is not None
        )
        return *decoded, moves
    return decoded if not move_ids else (decoded[0], decoded[1], decoded[2:])


def single_move_rows(store, job_id, *, dialect, original, decoders, evidence=None, admission=None):
    """Fetch at most two paths. Ambiguous or malformed rows keep their original diagnostics."""
    for name, method in original:
        bound = getattr(store, name)
        if getattr(bound, "__func__", None) is not method or bound.__self__ is not store:
            return NotImplemented
    if dialect in {"sqlite", "oracle", "postgresql"}:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            for_reader,
        )

        if for_reader(store) is not None:
            return NotImplemented
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    table = native.table
    aliases = (("job", "j"), ("run", "r"), ("move", "m"))
    fields = [
        f"{alias}.{field} AS {kind}_{field}" for kind, alias in aliases for field in _FIELDS[kind]
    ]
    keyed_types = dialect in {"mysql", "sqlserver", "oracle"}
    if keyed_types:
        fields.append("j.job_type_key AS indexed_type")
    correlated = table("agent_job_invocations")
    fields.extend(
        (
            "a.invocation_id AS indexed_invocation",
            "CASE WHEN EXISTS (SELECT 1 FROM "
            + correlated
            + " other WHERE other.job_id<>j.id AND (other.invocation_id=a.invocation_id "
            "OR other.invocation_id='?')) THEN 0 ELSE 1 END AS single_candidate",
        )
    )
    query = (
        ("SELECT TOP (2) " if dialect == "sqlserver" else "SELECT ")
        + ",".join(fields)
        + f" FROM {table('jobs')} j LEFT JOIN {table('runs')} r ON r.job_id=j.id "
        + f"LEFT JOIN {table('moves')} m ON m.run_id=r.id LEFT JOIN {correlated} a ON a.job_id=j.id "
        + f"WHERE j.id={native.bind('job_id')}"
        + (
            " FETCH FIRST 2 ROWS ONLY"
            if dialect == "oracle"
            else ""
            if dialect == "sqlserver"
            else " LIMIT 2"
        )
    )
    if evidence is not None:
        from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
        from branespace.data_layer.common.agent_custody.terminal.run_events import (
            model_run_candidates,
        )

        events, roots, windows, child_types, relations, move_id = evidence
        module = import_module(
            f"branespace.data_layer.{dialect}.substrate.events"
            + (".store" if dialect == "sqlite" else "")
        )
        if (
            type(events) is not module._MODEL_EVENT_STORE
            or events._connection is not store._connection
            or not all(
                getattr(getattr(events, name), "__func__", None) is method
                for name, method in module._MODEL_EVENT_READERS
            )
        ):
            return NotImplemented
        result = model_run_candidates(
            store._connection,
            windows,
            roots,
            child_types,
            relations=relations,
            move_id=move_id,
            dialect=dialect,
            decode=event_decoder(dialect),
            parents=(query, job_id),
            admission=admission,
            parent_columns=tuple(field.rsplit(" AS ", 1)[1] for field in fields),
        )
        if result is NotImplemented:
            return NotImplemented
        records, candidates = result
        parents = _single_move_values(records, decoders, keyed_types)
        return NotImplemented if parents is NotImplemented else (parents, candidates)
    records = _read(store._connection, query, {"job_id": job_id}, dialect=dialect, bound=2)
    return _single_move_values(records, decoders, keyed_types)


def _single_move_values(records, decoders, keyed_types):
    from hashlib import sha256

    from branespace.kernel.domain.extensions.runtime import RuntimeValidationError
    from branespace.kernel.ports.extensions.runtime import SingleMoveRows

    if not records:
        return SingleMoveRows(None, None, None, None)
    if len(records) != 1:
        return NotImplemented
    row = records[0]
    try:
        job, run, move = (
            None
            if row[kind + "_id"] is None
            else decode({field: row[kind + "_" + field] for field in _FIELDS[kind]})
            for kind, decode in zip(("job", "run", "move"), decoders, strict=True)
        )
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return NotImplemented
    index_matches = (
        not keyed_types or row["indexed_type"] == sha256(job.job_type.encode("utf-8")).digest()
    )
    invocation = (
        row["indexed_invocation"] if index_matches and row["single_candidate"] == 1 else None
    )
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
            _parts(request, dialect, include_moves=include_moves),
            dialect=dialect,
            maximum_rows=bound,
        )
        records = _read(session._connection, query, parameters, dialect=dialect, bound=bound)
        return decode_parents(records, request, dialect=dialect, include_moves=include_moves)

    # Closed model-start fragments have their own native witness and read
    # contract. Ordinary writer getters also keep their original fresh read;
    # a local mutation witness does not prove foreign-write absence there.
    # Only the admitted read snapshot owns this observation cache.
    return (
        read_observed_record(
            session.runtime,
            participant="runtime",
            key=(
                "parent_facts",
                dialect,
                include_moves,
                request.job_id,
                request.run_id,
                request.delegation_id,
                request.prefix_read_limit if include_moves else None,
            ),
            read=acquire,
        )
        if (
            type(session.transactions._storage_phase) is StorageObservationPhase
            and session.transactions._scope is None
        )
        else acquire()
    )


def decode_parents(records, request, *, dialect, include_moves):
    """Use the same native decoders for standalone and composed acquisitions."""
    grouped = {kind: [] for kind in _FIELDS}
    for record in records:
        kind = record["record_role"].removeprefix("currentness_")
        if kind not in grouped:
            raise TransactionScopeError("Selected Run facts have an unexpected owner.")
        value = {field: record[f"currentness_{kind}_{field}"] for field in _FIELDS[kind]}
        key = value[
            "id"
            if kind in ("job", "run", "move")
            else ("delegation_id" if kind == "delegation" else "run_id")
        ]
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
            ("job", job_from_row),
            ("run", run_from_row),
            ("delegation", _record_from_row),
        )
    }
    moves = tuple(
        move_from_row(row) for row in sorted(grouped["move"], key=lambda row: row["sequence"])
    )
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
    query, parameters = statement(
        _parts(request, dialect, include_moves=True)[3:], dialect=dialect, maximum_rows=bound
    )
    records = _read(session._connection, query, parameters, dialect=dialect, bound=bound)
    return decode_parents(records, request, dialect=dialect, include_moves=True)[3:]
