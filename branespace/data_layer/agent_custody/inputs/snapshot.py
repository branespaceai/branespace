"""Fixed queue read composition inside the adapter's existing operation boundary."""

from dataclasses import dataclass, replace

from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.transactions.phase import StorageObservationPhase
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
    suffix = (" OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY" if dialect == "sqlserver" else
              " FETCH FIRST 1 ROWS ONLY" if dialect == "oracle" else " LIMIT 1")
    query = (f"SELECT e.sequence FROM {table('events')} e WHERE e.event_type={bind('pair_kind')} "
             f"AND ({match}) ORDER BY e.sequence ")
    records = _read(connection, f"SELECT * FROM {table('events')} WHERE sequence IN (("
        + query + "ASC" + suffix + "),(" + query + "DESC" + suffix + ")) ORDER BY sequence",
        {"pair_identity": identity, "pair_kind": event_type}, dialect=dialect, bound=2)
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


def queue_heads_query(native, session_id, principal, inventory, creation):
    table = native.table("events")
    session_key = native.bind("session_id")
    values = {"session_id": session_id}
    heads = []
    for field, kinds in (("session_id", (_RENAMED,)), ("session_id", _ARCHIVE), ("conversation_id", (_ACCEPTED,))):
        # Event kinds and JSON field names belong to this fixed reader. Only
        # the two caller coordinates are bound, including the creation row.
        listed = ",".join("'" + kind + "'" for kind in kinds)
        heads.append(f"(SELECT MAX(e.sequence) FROM {table} e WHERE e.event_type IN ({listed}) AND "
                     + native.match(field, value=session_key) + ")")
    from branespace.data_layer.agent_custody.turns.candidates import worker_frontier_query

    fields = ("e.*,wf.sequence AS wf_sequence,wf.id AS wf_id,"
              "wf.turn_projection_revision AS wf_revision,wf.has_active AS wf_active")
    joins = " LEFT JOIN (" + worker_frontier_query(native) + ") wf ON 1=1"
    if inventory:
        from branespace.data_layer.agent_custody.inputs.personal_reads import deletion_presence

        values.update(deletion_principal=principal.principal_id, deletion_space=principal.private_space_id)
        fields += "," + deletion_presence(native, session_key) + " AS has_deletion"
        match = native.match("session_id", value=session_key)
        for label, relation, field, kind in (
            ("control", "conversation_input_controls", "session_id", CONTROL_EVENT),
            ("route", "conversation_routing_attempts", "conversation_id", ROUTING_ATTEMPT_EVENT),
        ):
            fields += (f",CASE WHEN EXISTS (SELECT 1 FROM {native.table(relation)} WHERE {field}={session_key}) "
                       f"OR EXISTS (SELECT 1 FROM {table} e WHERE e.event_type={native.bind(label)} AND "
                       f"({match})) THEN 1 ELSE 0 END AS has_{label}")
            values[label] = kind
    query = (f"SELECT {fields} FROM {table} e{joins} WHERE e.id={creation} "
             + "OR e.sequence IN (" + ",".join(heads) + ")")
    return query, values


def _session_heads(store, session, *, inventory=False, acquired=None):
    """Acquire the creation, two metadata heads and latest acceptance as one bounded set."""
    from branespace.data_layer.agent_custody.inputs.personal_reads import PersonalInputReadAdapter

    adapter = getattr(store, "_input_reads", None)
    if type(adapter) is not PersonalInputReadAdapter or not adapter.session_reads_current(store):
        return (store._events.get_event(session.source_event_id),
                store._conversations.latest_metadata_events(session.conversation_id),
                NotImplemented, None)
    if acquired is None:
        native = _Native(adapter.dialect)
        sql, values = queue_heads_query(
            native, session.conversation_id, store._principal_scope, inventory, native.bind("creation")
        )
        rows = _read(store._connection, sql + " ORDER BY e.sequence",
                     dict(values, creation=session.source_event_id), dialect=adapter.dialect, bound=4)
    else:
        rows = acquired
    if rows and rows[0]["wf_revision"] is not None:
        from branespace.data_layer.agent_custody.turns.candidates import observed_worker_frontier

        frontier = dict(sequence=rows[0]["wf_sequence"], id=rows[0]["wf_id"],
                        turn_projection_revision=rows[0]["wf_revision"], has_active=rows[0]["wf_active"])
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
        if event.event_type == _ACCEPTED and event.payload.get("conversation_id") == session.conversation_id:
            latest_turn = event.payload.get("turn_id")
    presence = ((rows[0]["has_control"], rows[0]["has_route"], rows[0]["has_deletion"]) if inventory and rows else None)
    if presence is not None and any(type(value) is not int or value not in (0, 1) for value in presence):
        raise PendingInputConflict("Personal queue inventory has invalid evidence.")
    return creation, tuple(metadata.values()), latest_turn, presence


def read_latest_turn_facts(store, session_id, *, history_floor=0, inventory=False):
    """Return the session and its checked turns within the caller's native operation.

    These detached records are local data for one composition, not a reusable
    permission or a cache on the adapter. Every new operation acquires them anew.
    """
    from branespace.data_layer.agent_custody.inputs.personal_reads import PersonalInputReadAdapter

    adapter = getattr(store, "_input_reads", None)
    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    joined = (type(phase) is StorageObservationPhase
              and (phase.scope is None or fixed_writer_reads_excluded(phase.session))
              and phase.session.ownership is store._ownership and phase.session.conversations is store._conversations
              and type(adapter) is PersonalInputReadAdapter and adapter.session_reads_current(store))
    if not joined:
        store._owner(session_id)
    heads = QueueSessionHeads(inventory) if joined else None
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
    creation, metadata, latest_turn, presence = _session_heads(
        store, session, inventory=inventory and joined, acquired=None if heads is None else heads.rows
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


def read_snapshot_facts(store, session_id):
    from branespace.data_layer.agent_custody.inputs.personal_reads import (
        PersonalInputReadAdapter,
        read_personal_list,
    )

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    adapter = getattr(store, "_input_reads", None)
    if (type(adapter) is PersonalInputReadAdapter and type(phase) is StorageObservationPhase
            and (phase.scope is None or fixed_writer_reads_excluded(phase.session)) and adapter.eligible(store)):
        cut = phase.checkpoint(phase.scope)
        floor = (store._require().transition_sequence or 0) if adapter.dialect == "sqlite" else 0
        session, turns, presence = read_latest_turn_facts(store, session_id, history_floor=floor, inventory=True)
    else:
        session, turns = store._latest_turn_facts(session_id)
        presence = None
    if presence is not None:
        phase.require_read_unchanged(phase.scope, cut)
        if presence[2] == 0 and store._operation_admission is not None:
            store._operation_admission[2][(session_id, store._principal_scope)] = False
    if presence is not None and session.latest_turn_id in turns:
        # The exact latest turn already passed personal origin/profile checks in
        # this cut. A busy record from another execution owner cannot enter here.
        latest = turns[session.latest_turn_id]
        records = read_personal_list(store, session_id, active=True, adapter=adapter,
                                     known_turns={latest.turn_id: latest})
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
    newest = None if presence is not None and presence[1] == 0 else max(
        store._route_candidates(session_id, active=False),
        key=lambda value: value[1],
        default=None,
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
        requested = missing[index:index + 100]
        found = store._personal_turns.get_many(requested, conversation_id=session_id, **store._turn_args())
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
