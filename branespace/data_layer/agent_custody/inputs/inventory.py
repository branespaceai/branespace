"""Fresh queue inventory after a cleanup-settled immutable canonical prefix.

The prefix only saves revalidation of unchanged closed/held input histories.
New canonical facts, projection-only damage and every active input remain
visible. A claim still validates current custody in its own writer.
"""

from contextlib import closing

from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.storage import storage_payload_digest


def candidate_inputs(store, read_candidates, *, dialect):
    """Publish a completed audit of the committed prefix after its owner settles."""
    proof = store._input_prefix
    if proof is None or not proof.eligible(store._scope):
        with closing(read_candidates()) as candidates:
            yield from candidates
        return
    try:
        current = store._require()
        native = _Native(dialect)
        table = native.table
        records = _read(
            store._connection,
            f"SELECT h.sequence,e.id,w.input_projection_revision FROM {table('worker_wake_state')} w "
            f"LEFT JOIN {table('event_type_heads')} h ON h.event_type='{INPUT_EVENT}' "
            f"LEFT JOIN {table('events')} e ON e.sequence=h.sequence WHERE w.singleton=1",
            {},
            dialect=dialect,
            bound=1,
        )
        if len(records) != 1:
            raise PendingInputConflict("Queue change evidence is unavailable.")
        row = records[0]
        sequence, revision = row["sequence"] or 0, row["input_projection_revision"]
        if (
            type(sequence) is not int
            or type(revision) is not int
            or sequence < 0
            or revision < 0
            or (sequence == 0) != (row["id"] is None)
        ):
            raise PendingInputConflict("Queue change evidence is invalid.")
        observed = (storage_payload_digest(current.to_payload()), sequence, row["id"], revision)
        prior = proof.frontier()
        if prior is not None and prior[0] == observed[0]:
            if (
                sequence < prior[1]
                or revision < prior[3]
                or sequence == prior[1]
                and observed[2] != prior[2]
            ):
                raise PendingInputConflict("Queue change evidence regressed.")
            for identities in _changed(store._connection, prior, native):
                with closing(read_candidates(input_ids=identities)) as candidates:
                    yield from candidates
        else:
            with closing(read_candidates()) as candidates:
                yield from candidates
        proof.stage_frontier(observed, transactions=store._transactions, scope=store._scope)
    except GeneratorExit:
        # Early positive probes cannot publish a partially checked prefix.
        raise
    except BaseException:
        proof.fail()
        raise


def _changed(connection, prior, native):
    bind, table, dialect = native.bind, native.table, native.dialect
    identity = native.identity("input_id")
    # SQLite's event-type index ends in the rowid (event sequence). The
    # input-identity index groups cheaply but scans the entire closed history.
    event_source = table("events") + " e"
    if dialect == "sqlite":
        event_source += " INDEXED BY events_event_type_idx"
    branches = (
        f"SELECT {identity} AS input_id FROM {event_source} "
        f"WHERE e.event_type='{INPUT_EVENT}' AND e.sequence>{bind('sequence')}",
        f"SELECT input_id FROM {table('input_projection_changes')} WHERE revision>{bind('revision')}",
        f"SELECT input_id FROM {table('conversation_pending_inputs')} "
        "WHERE state IN ('pending','dispatching','running','applied')",
    )
    if dialect == "oracle":
        aliases = ("e", "input_projection_changes", "conversation_pending_inputs")
        indexes = (
            "events_event_type_idx",
            "input_projection_change_revision",
            "input_worker_state_lookup",
        )
        branches = tuple(
            branch.replace("SELECT ", f"SELECT /*+ INDEX({alias} {index}) */ ", 1)
            for branch, alias, index in zip(branches, aliases, indexes, strict=True)
        )
    if dialect in {"sqlite", "mysql", "sqlserver"}:
        indexes = ("input_projection_change_revision", "input_worker_state_lookup")
        branches = (
            branches[0],
            *tuple(
                branch.replace(
                    " WHERE ",
                    (
                        f" INDEXED BY {index} WHERE "
                        if dialect == "sqlite"
                        else f" FORCE INDEX ({index}) WHERE "
                        if dialect == "mysql"
                        else f" WITH (INDEX({index})) WHERE "
                    ),
                    1,
                )
                for branch, index in zip(branches[1:], indexes, strict=True)
            ),
        )
    cursor = None
    while True:
        parameters = {"sequence": prior[1], "revision": prior[3]}
        if cursor is not None:
            parameters["cursor"] = cursor
        pages = []
        for index, branch in enumerate(branches):
            column = identity if index == 0 else "input_id"
            if cursor is not None:
                branch += f" AND ({column}>{bind('cursor')} OR {column} IS NULL)"
            order = f"CASE WHEN {column} IS NULL THEN 0 ELSE 1 END,{column}"
            if index == 0:
                branch += f" GROUP BY {column}"
                if dialect == "mysql":
                    # MySQL's ascending grouped key puts NULL first. Repeating the
                    # JSON extraction inside a CASE fails ONLY_FULL_GROUP_BY.
                    order = "input_id"
            branch += " ORDER BY " + order
            branch += _limit(dialect)
            pages.append(f"SELECT input_id FROM ({branch}) page_{index}")
        query = (
            "WITH candidates AS (" + " UNION ".join(pages) + ") SELECT input_id FROM candidates "
            "ORDER BY CASE WHEN input_id IS NULL THEN 0 ELSE 1 END,input_id" + _limit(dialect)
        )
        rows = _read(connection, query, parameters, dialect=dialect, bound=100)
        if not rows:
            return
        identities = tuple(validate_uuid("input_id", row["input_id"]) for row in rows)
        if (
            len(set(identities)) != len(identities)
            or cursor is not None
            and any(identity <= cursor for identity in identities)
        ):
            raise PendingInputConflict("Queue change cursor did not advance.")
        yield identities
        if len(identities) < 100:
            return
        cursor = identities[-1]


def _limit(dialect):
    return (
        " OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY"
        if dialect == "sqlserver"
        else (" FETCH FIRST 100 ROWS ONLY" if dialect == "oracle" else " LIMIT 100")
    )
