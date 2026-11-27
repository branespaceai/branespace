"""Bounded current intake locators on the caller's already admitted transaction.

The canonical source and physical projection are both candidates. Settled
history is inspected by explicit owner queries, not by every new submission.
"""

from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.storage import storage_payload_digest

_FAMILIES = (
    (
        "routing",
        "conversation_routing_attempts",
        "attempt_id",
        "conversation_id",
        "'submitted','failed','outcome_unknown','cancelled'",
        1,
    ),
    (
        "pending",
        "conversation_pending_inputs",
        "input_id",
        "session_id",
        "'completed','removed'",
        16,
    ),
    (
        "occurrence",
        "scheduled_occurrences",
        "occurrence_id",
        "session_id",
        "'completed','failed','cancelled','outcome_unknown','skipped'",
        4,
    ),
)


def _parameter(dialect, name):
    return ":" + name if dialect in {"sqlite", "oracle"} else "%(" + name + ")s"


@lru_cache(maxsize=30)
def _candidate_parts(dialect, kind, table, key, session_key, terminal, bound):
    """Compile only fixed dialect/family shapes. All conversation and claim data bind at use."""
    conversation = _parameter(dialect, "conversation")
    boundary = "(SELECT boundary_seq FROM intake_boundary)"
    claim = _parameter(dialect, "claim_" + kind)
    projection_scope = (
        f"(CASE WHEN p.state NOT IN ({terminal}) THEN p.{session_key} END)"
        if dialect == "oracle"
        else f"p.{session_key}"
    )
    projection_candidate = " AND p.intake_candidate=1" if dialect in {"mysql", "sqlserver"} else ""
    projection_state = (
        "1=1" if dialect in {"mysql", "sqlserver"} else f"p.state NOT IN ({terminal})"
    )
    projection_index = (
        f" INDEXED BY intake_{kind}_projection"
        if dialect == "sqlite"
        else f" WITH (INDEX(intake_{kind}_projection))"
        if dialect == "sqlserver"
        else f" FORCE INDEX (intake_{kind}_projection)"
        if dialect == "mysql"
        else ""
    )
    session_index = " FORCE INDEX (intake_current_session)" if dialect == "mysql" else ""
    origin_index = " FORCE INDEX (intake_current_origin)" if dialect == "mysql" else ""
    branches = (
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads{session_index}
        WHERE kind='{kind}' AND candidate=1 AND session_id={conversation}
            AND first_sequence>={boundary}""",
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads{origin_index}
        WHERE kind='{kind}' AND candidate=1 AND origin_session_id={conversation}
            AND first_sequence>={boundary}""",
        f"""SELECT p.{key},h.latest_event_id,h.event_sequence FROM {table} p{projection_index}
        LEFT JOIN conversation_intake_heads h ON h.kind='{kind}' AND h.record_id=p.{key}
        WHERE {projection_scope}={conversation} AND {projection_state}{projection_candidate}
            AND (h.first_sequence>={boundary} OR h.record_key IS NULL)""",
        f"""SELECT record_id,latest_event_id,event_sequence FROM conversation_intake_heads
        WHERE kind='{kind}' AND record_id={claim}""",
        f"""SELECT p.{key},h.latest_event_id,h.event_sequence FROM {table} p
        LEFT JOIN conversation_intake_heads h ON h.kind='{kind}' AND h.record_id=p.{key}
        WHERE p.{key}={claim}""",
    )

    # Intact prior reservations no longer compete. Return only evidence of
    # an inconsistent projection, a change across restoration, or an
    # orphaned managed origin, to the ordinary validating owner.
    invalid = [
        f"NOT EXISTS (SELECT 1 FROM {table} p WHERE p.{key}=h.record_id"
        " AND p.latest_event_id=h.latest_event_id)",
        "EXISTS (SELECT 1 FROM events t WHERE t.event_type='kernel.storage.history_transitioned.v1'"
        " AND t.sequence>h.first_sequence AND t.sequence<=h.event_sequence)",
    ]
    if kind == "pending":
        capture_id = _Native(dialect).match(
            "input_id", value="+h.record_id" if dialect == "sqlite" else "h.record_id"
        )
        invalid.append(
            "(NOT EXISTS (SELECT 1 FROM managed_pending_input_origins m WHERE m.input_id=h.record_id)"
            " AND EXISTS (SELECT 1 FROM events e WHERE e.event_type='kernel.conversation_inputs.origin.captured'"
            f" AND {capture_id}))"
        )
    for column, index in (("session_id", session_index), ("origin_session_id", origin_index)):
        branches += (
            f"""SELECT h.record_id,h.latest_event_id,h.event_sequence
            FROM conversation_intake_heads h{index}
            WHERE h.kind='{kind}' AND h.candidate=1 AND h.{column}={conversation}
                AND h.first_sequence<{boundary}
                AND ({" OR ".join(invalid)})""",
        )

    def limited(sql, maximum=bound + 1):
        if dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        if dialect == "oracle":
            return sql + f" FETCH FIRST {maximum} ROWS ONLY"
        return sql + f" LIMIT {maximum}"

    # Bound every branch before UNION/sort, including corrupt excess owners.
    union = " UNION ".join(
        f"SELECT * FROM ({limited(branch)}) branch_{i}" for i, branch in enumerate(branches)
    )
    name = "intake_" + kind
    return (
        name + "_candidates(record_id,latest_event_id,event_sequence) AS (" + union + ")",
        name
        + " AS ("
        + limited("SELECT * FROM " + name + "_candidates ORDER BY event_sequence,record_id")
        + ")",
    )


_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_PROJECTIONS = (
    (
        "attempt_id",
        "conversation_id",
        "request_key_digest",
        "state",
        "revision",
        "turn_id",
        "latest_event_id",
        "payload_json",
    ),
    (
        "input_id",
        "session_id",
        "mode",
        "revision",
        "state",
        "position",
        "command_object_id",
        "request_digest",
        "target_turn_id",
        "turn_id",
        "reason",
        "latest_event_id",
    ),
    (
        "occurrence_id",
        "definition_id",
        "revision",
        "due_at",
        "state",
        "session_id",
        "turn_id",
        "reason",
        "latest_event_id",
    ),
)


@dataclass(slots=True)
class IntakeCommand:
    """Inert command fields selected alongside the head that owns this input."""

    brane_id: str
    object_id: str
    rows: dict | None = None


@lru_cache(maxsize=10)
def _intake_query(dialect, with_command=False):
    ctes = [
        "intake_boundary AS (SELECT COALESCE(MAX(sequence),0) AS boundary_seq FROM events "
        "WHERE event_type='kernel.storage.history_transitioned.v1')"
    ]
    selectors, joins = [], []
    columns = ["k.family", "b.boundary_seq", *("e." + key + " AS event_" + key for key in _EVENT)]
    for index, family in enumerate(_FAMILIES):
        kind, table, key, *_ = family
        ctes.extend(_candidate_parts(dialect, *family))
        selectors.append(f"SELECT {index} AS family,record_id,latest_event_id FROM intake_{kind}")
        alias = f"p{index}"
        joins.append(f"LEFT JOIN {table} {alias} ON k.family={index} AND {alias}.{key}=k.record_id")
        for name in _PROJECTIONS[index]:
            field = '"' + name.upper() + '"' if dialect == "oracle" else name
            columns.append(f"{alias}.{field} AS {alias}_{name}")
    ctes.append("intake_members AS (" + " UNION ALL ".join(selectors) + ")")
    order = "k.family,e.sequence,k.record_id"
    source = (
        " FROM intake_boundary b LEFT JOIN intake_members k ON 1=1 "
        "LEFT JOIN events e ON e.id=k.latest_event_id " + " ".join(joins)
    )
    if not with_command:
        return (
            "WITH "
            + ",".join(ctes)
            + " SELECT "
            + ",".join(columns)
            + source
            + " ORDER BY "
            + order
        )

    from branespace.data_layer.common.agent_custody.inputs.command_rowsets import _command_row_parts

    definitions, fields = _command_row_parts(dialect)
    columns.append("ROW_NUMBER() OVER (ORDER BY " + order + ") AS intake_position")
    ctes.append("claimed_intake AS (SELECT " + ",".join(columns) + source + ")")
    # An input may compete with many other intake heads. Transfer its command
    # bytes only on the first row, including the empty-inventory sentinel.
    attached = [
        f"CASE WHEN i.intake_position=1 THEN {sql} END AS cmd_{name}" for name, sql in fields
    ]
    return (
        "WITH "
        + ",".join((*ctes, *definitions))
        + " SELECT i.*,"
        + ",".join(attached)
        + " FROM claimed_intake i ORDER BY i.intake_position"
    )


def read_current_intake(read, conversation_id, *, dialect, claims=None, command=None):
    """One cut for all three owners, including canonical-only and projection-only candidates."""
    if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
        raise ValueError("Unknown intake SQL dialect.")
    claims = {} if claims is None else claims
    if set(claims) - {"routing", "pending", "occurrence"}:
        raise ValueError("Unknown intake claim kind.")
    parameters = {
        **{"claim_" + row[0]: claims.get(row[0]) for row in _FAMILIES},
        "conversation": conversation_id,
    }
    if command is not None:
        from branespace.data_layer.common.agent_custody.inputs.command_rowsets import (
            command_parameters,
        )

        if (
            type(command) is not IntakeCommand
            or command.brane_id != claims.get("pending")
            or command.rows is not None
        ):
            raise PendingInputConflict("Captured command differs from the claimed intake.")
        parameters.update(command_parameters(command.brane_id, command.object_id))
    rows = read(_intake_query(dialect, command is not None), parameters)
    if not rows:
        raise PendingInputConflict("Current intake history is unavailable.")
    if command is not None:
        if rows[0]["intake_position"] != 1:
            raise PendingInputConflict("Captured command row is unavailable.")
        row = rows[0]
        columns = row.keys()  # sqlite3.Row iterates values when used directly.
        command.rows = {key[4:]: row[key] for key in columns if key.startswith("cmd_")}
    events, projections = ({}, {}, {}), ({}, {}, {})
    counts = [0, 0, 0]
    for row in rows:
        family = row["family"]
        if family is None:
            continue
        counts[family] += 1
        if counts[family] > _FAMILIES[family][-1]:
            raise PendingInputConflict("Current intake candidates exceed their bound.")
        if row["event_id"] is not None:
            events[family][row["event_id"]] = {key: row["event_" + key] for key in _EVENT}
        prefix, names = f"p{family}_", _PROJECTIONS[family]
        identity = row[prefix + names[0]]
        if identity is not None:
            projections[family][identity] = {key: row[prefix + key] for key in names}
    return (
        [event for group in events for event in group.values()],
        [list(group.values()) for group in projections],
        rows[0]["boundary_seq"],
    )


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
