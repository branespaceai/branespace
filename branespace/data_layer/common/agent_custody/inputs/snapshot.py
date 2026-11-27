"""Fixed queue read composition inside the adapter's existing operation boundary."""

from dataclasses import dataclass, replace

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_EVENT
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CONTROL_EVENT
from branespace.kernel.domain.agents.sessions.metadata import require_conversation_metadata
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.ports.agents.personal_pending_inputs import (
    PersonalQueueControl,
    PersonalQueueSnapshotFacts,
)


def read_history_pair(connection, event_type, key, identity, *, dialect, decode):
    """One indexed acquisition of the first and last canonical queue facts."""
    if key not in {"input_id", "session_id"}:
        raise PendingInputConflict("Invalid personal queue lookup.")
    native = _Native(dialect)
    table, bind = native.table, native.bind
    match = native.match(key, value=bind("pair_identity"))
    suffix = (
        " OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        if dialect == "sqlserver"
        else " FETCH FIRST 1 ROWS ONLY"
        if dialect == "oracle"
        else " LIMIT 1"
    )
    query = (
        f"SELECT e.sequence FROM {table('events')} e WHERE e.event_type={bind('pair_kind')} "
        f"AND ({match}) ORDER BY e.sequence "
    )
    records = _read(
        connection,
        f"SELECT * FROM {table('events')} WHERE sequence IN (("
        + query
        + "ASC"
        + suffix
        + "),("
        + query
        + "DESC"
        + suffix
        + ")) ORDER BY sequence",
        {"pair_identity": identity, "pair_kind": event_type},
        dialect=dialect,
        bound=2,
    )
    values = tuple(decode(record) for record in records)
    return (values[0], values[-1]) if values else (None, None)


def _selected_turn(store, turn_id, turns):
    if turn_id not in turns:
        return store.get_turn(turn_id)
    # The busy fence includes foreign execution owners. Reusing its record must
    # retain get_turn's separate personal origin/profile restriction.
    return store._personal_turns._require_selected(
        turns[turn_id], store._turn_args()["allowed_profiles"]
    )


_RENAMED = "kernel.conversation.session.renamed"
_ARCHIVE = ("kernel.conversation.session.archived", "kernel.conversation.session.restored")
_ACCEPTED = "kernel.conversation.turn.accepted"


@dataclass(slots=True)
class QueueSessionHeads:
    """The native metadata reader may return the canonical queue heads in the same result."""

    inventory: bool
    rows: tuple | None = None
    include_latest: bool = False
    latest: dict | None = None
    requested_input_id: str | None = None
    input_absent: bool = False
    include_route: bool = False


def queue_heads_query(native, session_id, principal, inventory, creation, *, include_route=False):
    table = native.table("events")
    session_key = native.bind("session_id")
    values = {"session_id": session_id}
    heads = []
    for field, kinds in (
        ("session_id", (_RENAMED,)),
        ("session_id", _ARCHIVE),
        ("conversation_id", (_ACCEPTED,)),
    ):
        # Event kinds and JSON field names belong to this fixed reader. Only
        # the two caller coordinates are bound, including the creation row.
        listed = ",".join("'" + kind + "'" for kind in kinds)
        heads.append(
            f"(SELECT MAX(e.sequence) FROM {table} e WHERE e.event_type IN ({listed}) AND "
            + native.match(field, value=session_key)
            + ")"
        )
    from branespace.data_layer.common.agent_custody.turns.candidates import worker_frontier_query

    fields = (
        "e.*,wf.sequence AS wf_sequence,wf.id AS wf_id,"
        "wf.turn_projection_revision AS wf_revision,wf.has_active AS wf_active"
    )
    joins = " LEFT JOIN (" + worker_frontier_query(native) + ") wf ON 1=1"
    match = native.match("session_id", value=session_key)
    if inventory or include_route:
        fields += (
            f",CASE WHEN EXISTS (SELECT 1 FROM {native.table('conversation_routing_attempts')} "
            f"WHERE conversation_id={session_key}) OR EXISTS (SELECT 1 FROM {table} e "
            f"WHERE e.event_type={native.bind('route')} AND ({match})) THEN 1 ELSE 0 END AS has_route"
        )
        values["route"] = ROUTING_ATTEMPT_EVENT
    if inventory:
        from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
            deletion_presence,
        )

        deletion, scope = deletion_presence(native, session_key, principal, namespace="queue")
        values.update(scope)
        fields += "," + deletion + " AS has_deletion"
        fields += (
            f",CASE WHEN EXISTS (SELECT 1 FROM {native.table('conversation_input_controls')} "
            f"WHERE session_id={session_key}) OR EXISTS (SELECT 1 FROM {table} e "
            f"WHERE e.event_type={native.bind('control')} AND ({match})) THEN 1 ELSE 0 END AS has_control"
        )
        values["control"] = CONTROL_EVENT
    query = (
        f"SELECT {fields} FROM {table} e{joins} WHERE e.id={creation} "
        + "OR e.sequence IN ("
        + ",".join(heads)
        + ")"
    )
    return query, values


def _session_heads(store, session, *, inventory=False, acquired=None):
    """Acquire the creation, two metadata heads and latest acceptance as one bounded set."""
    from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
        PersonalInputReadAdapter,
    )

    adapter = getattr(store, "_input_reads", None)
    if type(adapter) is not PersonalInputReadAdapter or not adapter.session_reads_current(store):
        return (
            store._events.get_event(session.source_event_id),
            store._conversations.latest_metadata_events(session.conversation_id),
            NotImplemented,
            None,
        )
    if acquired is None:
        native = _Native(adapter.dialect)
        sql, values = queue_heads_query(
            native,
            session.conversation_id,
            store._principal_scope,
            inventory,
            native.bind("creation"),
        )

        def read():
            return _read(
                store._connection,
                sql + " ORDER BY e.sequence",
                dict(values, creation=session.source_event_id),
                dialect=adapter.dialect,
                bound=4,
            )

        rows = _queue_head_rows(store, session, inventory, read)
    else:
        rows = acquired
    if rows and rows[0]["wf_revision"] is not None:
        from branespace.data_layer.common.agent_custody.turns.candidates import (
            observed_worker_frontier,
        )

        frontier = dict(
            sequence=rows[0]["wf_sequence"],
            id=rows[0]["wf_id"],
            turn_projection_revision=rows[0]["wf_revision"],
            has_active=rows[0]["wf_active"],
        )
        observed_worker_frontier(store._personal_turns, lambda: (frontier,))
    creation = latest_turn = None
    metadata = {}
    for row in rows:
        event = adapter.decode(row)
        if event.id == session.source_event_id:
            creation = event
        if event.payload.get("session_id") == session.conversation_id:
            if event.event_type == _RENAMED:
                metadata["title"] = event
            elif event.event_type in _ARCHIVE:
                metadata["archive"] = event
        if (
            event.event_type == _ACCEPTED
            and event.payload.get("conversation_id") == session.conversation_id
        ):
            latest_turn = event.payload.get("turn_id")
    presence = (
        (rows[0]["has_control"], rows[0]["has_route"], rows[0]["has_deletion"])
        if inventory and rows
        else None
    )
    if presence is not None and any(
        type(value) is not int or value not in (0, 1) for value in presence
    ):
        raise PendingInputConflict("Personal queue inventory has invalid evidence.")
    return creation, tuple(metadata.values()), latest_turn, presence


def _queue_head_rows(store, session, inventory, read):
    from branespace.data_layer.common.transactions.phase import read_observed_record

    return read_observed_record(
        store._conversations,
        participant="conversations",
        key=(
            "queue_heads",
            session.conversation_id,
            session.source_event_id,
            store._principal_scope,
            inventory,
        ),
        read=read,
    )


def read_submission_session(store, session_id):
    """Read private metadata and its queue evidence at the accepting writer's first lookup."""
    adapter = store._input_reads
    if not adapter.eligible(store) or not adapter.session_reads_current(store):
        return NotImplemented
    store._require_writer()
    phase = store._transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not store._scope
        or phase.session.conversations is not store._conversations
        or not fixed_writer_reads_excluded(phase.session)
    ):
        return NotImplemented
    cut = phase.read_checkpoint(store._scope)
    heads = QueueSessionHeads(False, include_latest=True, include_route=True)
    session = store._conversations.get_private_session(
        session_id, store._principal_scope, _queue_heads=heads
    )
    if session is not None and heads.rows is not None:
        phase.require_read_unchanged(store._scope, cut)
        _queue_head_rows(store, session, False, lambda: heads.rows)
        if heads.rows and all(
            type(row["has_route"]) is int and row["has_route"] == 0 for row in heads.rows
        ):
            from branespace.data_layer.common.agent_custody.inputs.routing_reads import (
                observed_active_route,
            )

            observed_active_route(phase.session.routing_attempts, session_id, lambda: None)
        if heads.latest is not None:
            from branespace.data_layer.common.agent_custody.turns.personal_reads import (
                observe_queue_turn,
            )

            observe_queue_turn(store, session, heads.latest)
    return session


def read_latest_turn_facts(
    store, session_id, *, history_floor=0, inventory=False, requested_input_id=None
):
    """Return the session and its checked turns within the caller's native operation.

    These detached records are local data for one composition, not a reusable
    permission or a cache on the adapter. Every new operation acquires them anew.
    """
    from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
        PersonalInputReadAdapter,
    )

    adapter = getattr(store, "_input_reads", None)
    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    joined = (
        type(phase) is StorageObservationPhase
        and (phase.scope is None or fixed_writer_reads_excluded(phase.session))
        and phase.session.ownership is store._ownership
        and phase.session.conversations is store._conversations
        and type(adapter) is PersonalInputReadAdapter
        and adapter.session_reads_current(store)
    )
    if not joined:
        store._owner(session_id)
    heads = None
    if joined:
        heads = QueueSessionHeads(
            inventory, include_latest=True, requested_input_id=requested_input_id
        )
    cut = phase.read_checkpoint(phase.scope) if joined else None
    session = store._conversations.get_private_session(
        session_id, store._principal_scope, **({"_queue_heads": heads} if joined else {})
    )
    if session is None:
        raise PendingInputConflict("Personal conversation is unavailable.")
    if joined:
        # get_private_session lends its checked ownership graph to the ordinary
        # owner validator on this very cut. The ownership policy still runs.
        store._owner(session_id)
    if heads is not None and heads.rows is not None:
        phase.require_read_unchanged(phase.scope, cut)
        if heads.input_absent:
            adapter.observe(
                store,
                ("canonical_input_set", (requested_input_id,), False),
                lambda: ((None, False),),
            )
    creation, metadata, latest_turn, presence = _session_heads(
        store,
        session,
        inventory=inventory and joined,
        acquired=None if heads is None else heads.rows,
    )
    require_conversation_metadata(session, creation=creation, latest_field_events=metadata)
    if session.archived:
        raise PendingInputConflict("Personal conversation is archived.")
    active = store._personal_turns.active_for_conversation(session_id, **store._turn_args())
    if (None if active is None else active.turn_id) != session.active_turn_id:
        raise PendingInputConflict("Personal conversation activity projection differs.")
    if latest_turn is NotImplemented:
        latest_turn = store._latest_accepted_turn_id(session_id)
    if latest_turn != session.latest_turn_id:
        raise PendingInputConflict("Personal conversation lost its canonical latest turn.")
    turns = {} if active is None else {active.turn_id: active}
    if session.latest_turn_id is not None:
        if heads is not None and heads.latest is not None and session.latest_turn_id not in turns:
            from branespace.data_layer.common.agent_custody.turns.personal_reads import (
                observe_queue_turn,
            )

            phase.require_read_unchanged(phase.scope, cut)
            observe_queue_turn(store, session, heads.latest)
        latest = _selected_turn(store, session.latest_turn_id, turns)
        if (
            latest is None
            or latest.conversation_id != session_id
            or latest.state != session.latest_turn_state
        ):
            raise PendingInputConflict("Personal conversation latest turn differs.")
        turns[latest.turn_id] = latest
        if latest.accepted_event_sequence <= history_floor:
            session = replace(session, turn_count=0, latest_turn_id=None, latest_turn_state=None)
    return (session, turns, presence) if inventory else (session, turns)


def read_snapshot_facts(store, session_id, *, requested_input_id=None, include_claim_command=False):
    from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
        PersonalInputReadAdapter,
        read_personal_list,
    )

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    adapter = getattr(store, "_input_reads", None)
    if (
        type(adapter) is PersonalInputReadAdapter
        and type(phase) is StorageObservationPhase
        and (phase.scope is None or fixed_writer_reads_excluded(phase.session))
        and adapter.eligible(store)
    ):
        cut = phase.checkpoint(phase.scope)
        floor = (store._require().transition_sequence or 0) if adapter.dialect == "sqlite" else 0
        session, turns, presence = read_latest_turn_facts(
            store,
            session_id,
            history_floor=floor,
            inventory=True,
            requested_input_id=requested_input_id,
        )
    else:
        session, turns = store._latest_turn_facts(session_id)
        presence = None
    if presence is not None:
        phase.require_read_unchanged(phase.scope, cut)
        if presence[2] == 0 and store._operation_admission is not None:
            store._operation_admission[2][(session_id, store._principal_scope)] = False
    if presence is not None and (session.latest_turn_id in turns or include_claim_command):
        # The exact latest turn already passed personal origin/profile checks in
        # this cut. A busy record from another execution owner cannot enter here.
        known = (
            {session.latest_turn_id: turns[session.latest_turn_id]}
            if session.latest_turn_id in turns
            else {}
        )
        records = read_personal_list(
            store,
            session_id,
            active=True,
            adapter=adapter,
            known_turns=known,
            include_claim_command=include_claim_command,
        )
    else:
        records = store.list(session_id)
    if presence is not None:
        phase.require_unchanged(phase.scope, cut)
        if presence[1] == 0:
            # The same query covered every projected and canonical route. A
            # later claim in this unchanged cut still validates session ownership.
            adapter.observe(store, ("active_routes", session_id), tuple)
    if presence is not None and presence[0] == 0:
        control = dict(session_id=session_id, revision=0, paused=False, reviewed_turn_id=None)
        reviewed = floor
    else:
        control, reviewed = store._control(session_id)
    newest = (
        None
        if presence is not None and presence[1] == 0
        else max(
            store._route_candidates(session_id, active=False),
            key=lambda value: value[1],
            default=None,
        )
    )
    route = None if newest is None or newest[1] <= reviewed else newest[0]
    turn_ids = dict.fromkeys(
        identity
        for identity in (
            session.active_turn_id,
            *(r.turn_id if r.mode == "queue" else r.target_turn_id for r in records),
        )
        if identity is not None
    )
    missing = tuple(identity for identity in turn_ids if identity not in turns)
    for index in range(0, len(missing), 100):
        requested = missing[index : index + 100]
        found = store._personal_turns.get_many(
            requested, conversation_id=session_id, **store._turn_args()
        )
        turns.update(zip(requested, found, strict=True))
    return PersonalQueueSnapshotFacts(
        session=session,
        inputs=records,
        control=PersonalQueueControl(**control),
        route_since_control=route,
        latest_route=None if newest is None else newest[0],
        turns=tuple(
            (identity, None if turns[identity] is None else _selected_turn(store, identity, turns))
            for identity in turn_ids
        ),
    )


_PAGE = 16


@dataclass(frozen=True, slots=True)
class InputVisit:
    principal: object
    identities: tuple
    inventory: str | None
    claim: bool
    fields: tuple
    command_names: tuple
    part: tuple


def input_visit(session, request, principal):
    from branespace.data_layer.common.agent_custody.inputs.personal_reads import (
        PersonalInputReadAdapter,
        input_query,
    )

    inventory = request.conversation_id if request.queue in ("claim", "inventory") else None
    identities = (request.input_id,) if request.input_id is not None and inventory is None else ()
    if not identities and inventory is None:
        return None
    if session.transactions._scope is not None and not fixed_writer_reads_excluded(session):
        return None
    store = session.personal_inputs
    adapter = store._input_reads
    if type(adapter) is not PersonalInputReadAdapter or not adapter.session_reads_current(store):
        return None
    claim = request.queue == "claim"
    if claim and not adapter.original_claim_readers(store):
        return None
    native = _Native(adapter.dialect)
    ctes, selection, fields, params, command_names = input_query(
        native,
        principal,
        identities,
        inventory,
        joined_links=True,
        include_claim_command=claim,
    )
    suffix = (
        f" OFFSET 0 ROWS FETCH NEXT {_PAGE + 1} ROWS ONLY"
        if adapter.dialect == "sqlserver"
        else f" FETCH FIRST {_PAGE + 1} ROWS ONLY"
        if adapter.dialect == "oracle"
        else f" LIMIT {_PAGE + 1}"
    )
    page = (
        "input_visit_page AS (" + selection + " ORDER BY s.selector_index,e.sequence" + suffix + ")"
    )
    numbered = (
        "input_visit_rows AS (SELECT ivp.*,ROW_NUMBER() OVER (ORDER BY selector_index,fact_sequence) "
        "AS iv_position FROM input_visit_page ivp)"
    )
    part = (
        (ctes, page, numbered),
        (
            "SELECT 'visit_inputs' AS record_role,'1' AS record_key,iv_position AS record_position "
            "FROM input_visit_rows",
        ),
        tuple(f"iv.{field} AS iv_{field}" for field in fields),
        (
            "LEFT JOIN input_visit_rows iv ON k.record_role='visit_inputs' AND iv.iv_position=k.record_position",
        ),
        params,
    )
    return InputVisit(principal, identities, inventory, claim, fields, command_names, part)


def input_rows(visit, records):
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    rows = sorted(
        (row for row in records if row["record_role"] == "visit_inputs"),
        key=lambda r: r["record_position"],
    )
    if len(rows) > _PAGE + 1 or any(
        row["record_key"] != "1" or row["record_position"] != index
        for index, row in enumerate(rows, 1)
    ):
        raise TransactionScopeError("The queue admission page is incomplete.")
    if len(rows) > _PAGE:
        return None
    values = tuple({field: row["iv_" + field] for field in visit.fields} for row in rows)
    return (
        (visit.principal, visit.identities, visit.inventory, visit.claim),
        values,
        visit.command_names,
    )


def admitted_input_rows(adapter, store, principal, identities, inventory, claim):
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not store._scope
        or phase.session._connection is not store._connection
        or not adapter.session_reads_current(store)
        or claim
        and not adapter.original_claim_readers(store)
    ):
        return None
    # Both reader() and bound() legitimately return a principal-scoped copy of
    # this participant. Its graph, command and history owners must remain exact.
    original = phase.session.personal_inputs
    if type(original) is not type(store) or any(
        getattr(original, attr) is not getattr(store, attr)
        for attr in (
            "_connection",
            "_transactions",
            "_input_reads",
            "_events",
            "_relations",
            "_ownership",
            "_deletions",
            "_identities",
            "_history",
            "_personal_turns",
            "_commands",
            "_branes",
            "_conversations",
        )
    ):
        return None
    phase.require_scope(phase.scope)
    key = principal, identities, inventory, claim
    if (
        phase._entry_visit is phase.observation
        and phase.observation.input_rows is not None
        and (phase.scope is None or initial_writer_admission(phase) is phase.observation)
    ):
        selector, rows, commands = phase.observation.input_rows
        if selector == key:
            return rows, commands
    if phase.scope is not None:
        retained = phase._read_records.retained(("personal_inputs", ("entry_rows", key)))
        if retained is not NotImplemented:
            return retained
    return None
