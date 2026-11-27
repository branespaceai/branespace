"""The short Run prefix used by standard and function-tool terminal inspection."""

from functools import lru_cache

from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS, _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.ports.extensions.runtime import RunInspectionPrefix


@lru_cache(maxsize=5)
def _prefix_query(dialect):
    native = _Native(dialect)
    table, job = native.table, native.bind("job")

    def first(select, count):
        if dialect == "sqlserver":
            return f"SELECT TOP ({count}) " + select
        limit = f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}"
        return "SELECT " + select + limit

    runs = first(
        f"id,job_id,state,created_at,updated_at FROM {table('runs')} WHERE job_id={job}", 2
    )
    moves = first(
        "m.* FROM " + table("moves") + " m JOIN only_run r ON r.id=m.run_id ORDER BY m.sequence",
        101,
    )
    fields = []
    for kind, alias in (("job", "j"), ("run", "r"), ("move", "m")):
        for name in _FIELDS[kind]:
            value = f"{alias}.{name}"
            if kind == "job" and name == "payload_json":
                # Return the Job payload once, even when a hundred Moves are present.
                value = (
                    f"CASE WHEN m.sequence IS NULL OR m.sequence=(SELECT MIN(sequence) FROM first_moves) "
                    f"THEN {value} END"
                )
            fields.append(f"{value} AS {kind}_{name}")
    return (
        f"WITH candidate_runs AS ({runs}), only_run AS (SELECT * FROM candidate_runs "
        f"WHERE (SELECT COUNT(*) FROM candidate_runs)=1), first_moves AS ({moves}) "
        f"SELECT {','.join(fields)} FROM {table('jobs')} j JOIN only_run r ON r.job_id=j.id "
        f"LEFT JOIN first_moves m ON m.run_id=r.id WHERE j.id={job} ORDER BY m.sequence"
    )


def read_inspection_prefix(store, job_id, *, dialect, originals, decoders):
    if (
        type(job_id) is not str
        or not job_id
        or any(
            getattr(getattr(store, name), "__func__", None) is not original
            for name, original in originals
        )
    ):
        return NotImplemented
    if dialect in {"sqlite", "oracle", "postgresql"}:
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            for_reader,
        )

        if for_reader(store) is not None:
            return NotImplemented
    rows = _read(
        store._connection, _prefix_query(dialect), {"job": job_id}, dialect=dialect, bound=101
    )
    if not rows or len(rows) > 100:
        return NotImplemented

    def record(row, kind):
        return {name: row[kind + "_" + name] for name in _FIELDS[kind]}

    try:
        job = decoders[0](record(rows[0], "job"))
        run = decoders[1](record(rows[0], "run"))
        moves = tuple(
            decoders[2](record(row, "move")) for row in rows if row["move_id"] is not None
        )
    except KeyError, TypeError, ValueError, RecursionError:
        return NotImplemented
    if (
        job.id != job_id
        or run.job_id != job.id
        or any(
            move.run_id != run.id or move.sequence != position
            for position, move in enumerate(moves, 1)
        )
    ):
        return NotImplemented
    return RunInspectionPrefix(job, run, moves)
