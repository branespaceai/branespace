"""Conversation-scoped candidate selection for native personal turn readers.

Canonical and projected identities both select candidates. Once selected, all
of a turn's lifecycle facts are read, including facts naming another conversation.
The existing domain validators still decide whether a candidate is active or has
a valid terminal closure. Workers audit the full prefix once, then select fresh
canonical changes, projection changes and active work through their indexes.
"""

from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.substrate.storage import storage_payload_digest


def conversation_candidate_query(
    *,
    turn_key: str,
    conversation_key: str,
    conversation_bind: str,
    ordering: str,
    history_column: bool = True,
    dialect: str = "sqlite",
) -> str:
    """Compose closed adapter SQL fragments; values are supplied as native binds."""
    kinds = ",".join("'" + kind + "'" for kind in TURN_EVENT_TYPES)
    history = (
        "projected.history_id AS candidate_history_id,"
        if history_column
        else ("projected.history_transition_id AS candidate_history_transition_id,")
    )
    native = _Native(dialect)
    turn = turn_key.replace("payload_json", "e.payload_json")
    conversation = conversation_key.replace("payload_json", "e.payload_json")
    scoped = native.match("conversation_id", value=conversation_bind)
    match = native.match("turn_id", value="+c.turn_id" if dialect == "sqlite" else "c.turn_id")
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    extra, source, hint = "", f"candidates c {join} {native.table('events')} e ON ({match})", ""
    if dialect == "oracle":
        from branespace.data_layer.oracle.database.event_queries import EXECUTION_LOOKUPS

        # A scalar equality for each real/fallback key lets Oracle seek the
        # candidate index. The full original typed identity still decides.
        locator = EXECUTION_LOOKUPS["turn_id"].replace("payload_json", "e.payload_json")
        extra = (
            ", lookup_keys AS (SELECT turn_id,turn_id AS lookup_key FROM candidates "
            "UNION SELECT turn_id,'?' FROM candidates)"
        )
        source = f"lookup_keys c JOIN events e ON ({locator})=c.lookup_key AND ({match})"
        hint = "/*+ LEADING(c e) USE_NL(e) INDEX(e events_correlation_turn_id) */ "
    scoped_hint = (
        "/*+ INDEX(e events_correlation_conversation_id) */ " if dialect == "oracle" else ""
    )
    exact_turn = "+c.turn_id" if dialect == "sqlite" else "c.turn_id"
    return f"""
        WITH candidates AS (
            SELECT {scoped_hint}{turn} AS turn_id FROM {native.table("events")} e
            WHERE event_type IN ({kinds}) AND ({scoped}) AND {conversation}={conversation_bind}
            UNION SELECT turn_id FROM {native.table("conversation_agent_turns")}
            WHERE conversation_id={conversation_bind}
        ){extra}, facts AS (
            SELECT {hint}e.*, c.turn_id AS candidate_turn_id,
                ROW_NUMBER() OVER (PARTITION BY c.turn_id ORDER BY e.sequence) AS first_rank
            FROM {source} WHERE e.event_type IN ({kinds}) AND {turn}={exact_turn}
        )
        SELECT candidates.turn_id AS selected_turn_id,
            CASE WHEN projected.turn_id IS NOT NULL THEN 1 ELSE 0 END AS candidate_projected,
            projected.state AS candidate_state, {history} facts.*
        FROM candidates
        LEFT JOIN {native.table("conversation_agent_turns")} projected ON projected.turn_id=candidates.turn_id
        LEFT JOIN facts ON facts.candidate_turn_id=candidates.turn_id AND facts.first_rank<=9
            AND (projected.turn_id IS NULL OR projected.state IN
                ('completed','failed','cancelled','outcome_unknown'))
        ORDER BY {ordering}, facts.sequence
    """


def conversation_inventory_parts(
    conversation_id,
    *,
    dialect,
    after_sequence,
    before_sequence,
    limit,
    terminal,
    include_sequence=False,
):
    """The original canonical/projection inventory, also composable in a closed read.

    Do not select only an expected turn. Missing projections, conflicting accepted
    coordinates and native malformed-identity sentinels must still be observable.
    """
    native = _Native(dialect)
    bind, table = native.bind, native.table
    turn = native.identity("turn_id").replace("e.payload_json", "payload_json")
    match = (
        native.match("conversation_id", value=bind("pi_conversation"))
        .replace("e.payload_json", "payload_json")
        .replace("e.correlation_", "correlation_")
    )
    parameters = {"pi_conversation": conversation_id}
    parameters.update({f"pi_kind{i}": value for i, value in enumerate(TURN_EVENT_TYPES)})
    kinds = ",".join(bind(f"pi_kind{i}") for i in range(len(TURN_EVENT_TYPES)))
    latest = (
        " AND EXISTS (SELECT 1 FROM pi_facts z WHERE z.turn_id=a.turn_id "
        "AND z.fact_rank=1 AND z.event_type IN ('kernel.conversation.turn.completed',"
        "'kernel.conversation.turn.failed','kernel.conversation.turn.cancelled'))"
        if terminal
        else ""
    )
    # SQLite/PostgreSQL previously joined accepted facts to the same inventory;
    # that join excludes NULL identities. Native typed readers preserve NULL
    # sentinels ahead of the cursor so malformed facts cannot disappear.
    if dialect in ("sqlite", "postgresql"):
        latest = " AND a.turn_id IS NOT NULL" + latest
    elif terminal:
        latest = " AND (a.turn_id IS NULL OR " + latest.removeprefix(" AND ") + ")"
    projected = " AND state IN ('completed','failed','cancelled')" if terminal else ""
    ctes = [
        f"pi_facts AS (SELECT {turn} AS turn_id,sequence,event_type,ROW_NUMBER() OVER "
        f"(PARTITION BY {turn} ORDER BY sequence DESC) AS fact_rank FROM {table('events')} "
        f"WHERE event_type IN ({kinds}) AND ({match}))",
        "pi_candidates AS (SELECT a.turn_id,a.sequence AS accepted_sequence FROM pi_facts a "
        "WHERE a.event_type='kernel.conversation.turn.accepted'"
        + latest
        + " UNION SELECT turn_id,COALESCE((SELECT MIN(sequence) FROM pi_facts "
        "WHERE pi_facts.turn_id=t.turn_id AND event_type='kernel.conversation.turn.accepted'),"
        f"accepted_event_sequence) FROM {table('conversation_agent_turns')} t "
        f"WHERE conversation_id={bind('pi_conversation')}" + projected + ")",
        "pi_inventory AS (SELECT turn_id,MIN(accepted_sequence) AS accepted_sequence "
        "FROM pi_candidates GROUP BY turn_id)",
    ]
    filters = []
    for name, value, operator in (("after", after_sequence, ">"), ("before", before_sequence, "<")):
        if value is not None:
            parameters["pi_" + name] = value
            filters.append("accepted_sequence" + operator + bind("pi_" + name))
    where = " AND ".join(filters) or "1=1"
    order = "accepted_sequence " + ("DESC" if terminal else "ASC")
    if dialect not in ("sqlite", "postgresql"):
        where = "turn_id IS NULL OR (" + where + ")"
        order = "CASE WHEN turn_id IS NULL THEN 0 ELSE 1 END," + order
    parameters["pi_limit"] = limit
    columns = "turn_id,accepted_sequence" if include_sequence else "turn_id"
    query = "SELECT " + columns + " FROM pi_inventory WHERE " + where + " ORDER BY " + order
    query += (
        " OFFSET 0 ROWS FETCH NEXT " + bind("pi_limit") + " ROWS ONLY"
        if dialect == "sqlserver"
        else " FETCH FIRST " + bind("pi_limit") + " ROWS ONLY"
        if dialect == "oracle"
        else " LIMIT " + bind("pi_limit")
    )
    return ctes, query, parameters


def conversation_inventory_query(conversation_id, **selectors):
    ctes, query, parameters = conversation_inventory_parts(conversation_id, **selectors)
    return "WITH " + ",".join(ctes) + " " + query, parameters


def worker_frontier_query(native):
    kinds = ",".join("'" + kind + "'" for kind in TURN_EVENT_TYPES)
    return (
        f"SELECT h.sequence,e.id,w.turn_projection_revision,CASE WHEN EXISTS (SELECT 1 FROM "
        f"{native.table('conversation_agent_turns')} WHERE state IN ('queued','running','cancellation_requested')) "
        f"THEN 1 ELSE 0 END AS has_active FROM {native.table('worker_wake_state')} w "
        f"LEFT JOIN (SELECT MAX(sequence) AS sequence FROM {native.table('event_type_heads')} "
        f"WHERE event_type IN ({kinds})) h ON 1=1 "
        f"LEFT JOIN {native.table('events')} e ON e.sequence=h.sequence WHERE w.singleton=1"
    )


def observed_worker_frontier(personal, read):
    from branespace.data_layer.common.transactions.admission_rows import read_observed_record
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(personal._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.personal_turns is not personal
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
    ):
        return read()
    from branespace.data_layer.common.agent_custody.turns.private_visit import admitted_worker_rows

    observed = admitted_worker_rows(personal)
    return read_observed_record(
        personal,
        participant="personal_turns",
        key=("worker_frontier",),
        read=read if observed is None else lambda: (dict(observed[0]),),
    )


def active_candidate_ids(store, conversation_id, history, read):
    """Keep only candidate identities from this exact native cut; every caller validates its own records."""
    from branespace.data_layer.common.transactions.admission_rows import read_observed_record
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.turns is not store
        or phase.session._connection is not store._connection
        or phase.observation.history != history
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
    ):
        return read(conversation_id)
    return read_observed_record(
        store,
        participant="turns",
        key=("active_candidates", conversation_id, history.history_id),
        read=lambda: read(conversation_id),
    )


def worker_frontier(personal, current, scope, *, dialect):
    """Protected closure inputs; never authority to claim or disclose work.

    A cold owner retains the complete audit. Afterwards every changed canonical
    identity and projection, plus active work, is revalidated in its fresh read.
    """
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.agent_custody.turns.personal_reads import (
        PersonalTurnReadAdapter,
    )

    proof = personal._no_work_proof
    if (
        proof is None
        or not proof.eligible(scope)
        or type(personal._read_adapter) is not PersonalTurnReadAdapter
        or any(
            name in vars(personal)
            for name in (
                "_active_candidates",
                "_candidate_records",
                "_idle_selection",
                "_facts",
                "_require_terminal_closure",
            )
        )
    ):
        return None, None, False
    native = _Native(dialect)
    records = observed_worker_frontier(
        personal,
        lambda: _read(
            personal._connection, worker_frontier_query(native), {}, dialect=dialect, bound=1
        ),
    )
    if len(records) != 1:
        raise AgentSessionTurnValidationError("Worker change evidence is unavailable.")
    row = records[0]
    sequence, revision = row["sequence"] or 0, row["turn_projection_revision"]
    if (
        type(sequence) is not int
        or type(revision) is not int
        or sequence < 0
        or revision < 0
        or (sequence == 0) != (row["id"] is None)
    ):
        raise AgentSessionTurnValidationError("Worker change evidence is invalid.")
    observed = (storage_payload_digest(current.to_payload()), sequence, row["id"], revision)
    prior = proof.frontier()
    if prior is not None and prior[0] == observed[0]:
        if (
            sequence < prior[1]
            or revision < prior[3]
            or sequence == prior[1]
            and observed[2] != prior[2]
        ):
            proof.fail()
            raise AgentSessionTurnValidationError("Worker change evidence regressed.")
    else:
        prior = None
    has_active = row["has_active"]
    if type(has_active) is not int or has_active not in (0, 1):
        raise AgentSessionTurnValidationError("Worker active-turn evidence is invalid.")
    return observed, prior, prior == observed and has_active == 0


def worker_page(native, prior, cursor, limit):
    """Return bounded changed identities plus independent evidence for every terminal candidate."""
    dialect, bind, table = native.dialect, native.bind, native.table
    kinds = ",".join("'" + kind + "'" for kind in TURN_EVENT_TYPES)
    turn_key = native.identity("turn_id")
    branches = (
        f"SELECT {turn_key} AS turn_id FROM {table('events')} e WHERE e.event_type IN ({kinds}) "
        f"AND e.sequence>{bind('wc_sequence')}",
        f"SELECT turn_id FROM {table('turn_projection_changes')} WHERE revision>{bind('wc_revision')}",
        f"SELECT turn_id FROM {table('conversation_agent_turns')} "
        "WHERE state IN ('queued','running','cancellation_requested')",
    )
    if dialect in {"sqlite", "mysql", "sqlserver"}:
        indexes = ("turn_projection_change_revision", "turn_worker_state_lookup")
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
    parameters = {"wc_sequence": prior[1], "wc_revision": prior[3]}
    if cursor is not None:
        parameters["wc_cursor"] = cursor
    end = (
        f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
        if dialect == "sqlserver"
        else f" FETCH FIRST {limit} ROWS ONLY"
        if dialect == "oracle"
        else f" LIMIT {limit}"
    )
    pages = []
    for index, branch in enumerate(branches):
        column = turn_key if index == 0 else "turn_id"
        if cursor is not None:
            branch += f" AND ({column}>{bind('wc_cursor')} OR {column} IS NULL)"
        order = f"CASE WHEN {column} IS NULL THEN 0 ELSE 1 END,{column}"
        if index == 0:
            branch += f" GROUP BY {column}"
            if dialect == "mysql":
                # Ascending MySQL keys sort NULL first. The grouped alias also
                # satisfies ONLY_FULL_GROUP_BY for the extracted JSON value.
                order = "turn_id"
        branch += " ORDER BY " + order + end
        pages.append(f"SELECT turn_id FROM ({branch}) page_{index}")
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    match = native.match("turn_id", value="+q.turn_id" if dialect == "sqlite" else "q.turn_id")
    ctes = (
        "wc_candidates AS (" + " UNION ".join(pages) + ")",
        "wc_requested AS (SELECT turn_id FROM wc_candidates ORDER BY "
        "CASE WHEN turn_id IS NULL THEN 0 ELSE 1 END,turn_id" + end + ")",
        "wc_facts AS (SELECT q.turn_id AS candidate_turn_id,e.*,"
        "ROW_NUMBER() OVER(PARTITION BY q.turn_id ORDER BY e.sequence) AS first_rank "
        f"FROM wc_requested q {join} {table('events')} e ON ({match}) WHERE e.event_type IN ({kinds}))",
    )
    history = (
        "p.history_transition_id AS candidate_history_transition_id"
        if dialect == "sqlite"
        else "p.history_id AS candidate_history_id"
    )
    query = (
        "SELECT q.turn_id AS selected_turn_id,CASE WHEN p.turn_id IS NULL THEN 0 ELSE 1 END AS candidate_projected,"
        "p.state AS candidate_state,"
        + history
        + ",f.sequence,f.id,f.event_type,f.actor_id,f.source,"
        "f.payload_json,f.created_at FROM wc_requested q "
        f"LEFT JOIN {table('conversation_agent_turns')} p ON p.turn_id=q.turn_id "
        "LEFT JOIN wc_facts f ON f.candidate_turn_id=q.turn_id AND f.first_rank<=9 "
        "AND (p.turn_id IS NULL OR p.state IN ('completed','failed','cancelled','outcome_unknown'))"
    )
    return ctes, query, parameters


def changed_worker_candidates(personal, principal, current, prior, *, dialect):
    """Stream every changed identity and active turn; the small entry page can satisfy the first read."""
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.agent_custody.turns.private_visit import admitted_worker_rows

    native = _Native(dialect)
    cursor = None
    observed = admitted_worker_rows(personal)
    while True:
        if (
            cursor is None
            and observed is not None
            and observed[1] == prior
            and observed[2] is not None
        ):
            rows, limit = observed[2], 4
        else:
            limit = 100
            parts, records, parameters = worker_page(native, prior, cursor, limit)
            query = "WITH " + ",".join(parts) + " " + records + " ORDER BY q.turn_id,f.sequence"
            rows = _read(personal._connection, query, parameters, dialect=dialect, bound=9 * limit)
        identities = tuple(
            dict.fromkeys(validate_uuid("turn_id", row["selected_turn_id"]) for row in rows)
        )
        if (
            len(identities) > limit
            or cursor is not None
            and any(identity <= cursor for identity in identities)
        ):
            raise AgentSessionTurnValidationError("Worker change cursor did not advance.")
        yield from personal._candidate_records(iter(rows), principal, current)
        if len(identities) < limit:
            return
        cursor = identities[-1]


def active_conversation_candidates(
    personal, principal, current, scope, conversation_id, *, dialect
):
    """Reuse only a settled canonical closure prefix, then read every change.

    The prefix contains no messages or permission decisions. Changed projections
    and canonical facts, including malformed or foreign-conversation facts, are
    validated before filtering. A writer consumes the prefix but never publishes
    its uncommitted extension. Cold owners keep the complete canonical audit.
    """
    observed, prior, empty = worker_frontier(personal, current, scope, dialect=dialect)
    if empty:
        return ()
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    proof = personal._no_work_proof
    phase = getattr(personal._transactions, "_storage_phase", None)
    local_key = None
    if (
        observed is not None
        and type(phase) is StorageObservationPhase
        and phase.session.personal_turns is personal
        and (scope is None or fixed_writer_reads_excluded(phase.session))
        and personal._read_adapter._current_readers(personal, current)
    ):
        local_key = (conversation_id, principal.principal_id, principal.private_space_id, observed)
        if proof.conversation_is_empty(local_key):
            return ()
    # A complete conversation scan certifies only this conversation. In a
    # pristine serialized writer its input was already committed before entry.
    # A later caller compares both fresh heads after checking current ownership.
    pristine = (
        local_key is not None
        and scope is not None
        and dialect == "sqlite"
        and personal._transactions.pristine_writer(scope)
    )
    if prior is not None:
        result = tuple(
            changed_worker_candidates(personal, principal, current, prior, dialect=dialect)
        )
    else:
        with personal._active_candidates(
            principal, current, conversation_id=conversation_id
        ) as records:
            result = tuple(records)
    if (
        local_key is not None
        and (scope is None or pristine and personal._transactions.pristine_writer(scope))
        and not any(
            row is not None
            and row.conversation_id == conversation_id
            and row.state in {"queued", "running", "cancellation_requested"}
            for row in result
        )
    ):
        proof.stage_empty_conversation(local_key, pristine_scope=scope)
    return result
