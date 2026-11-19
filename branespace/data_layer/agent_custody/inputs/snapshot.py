"""Fixed queue read composition inside the adapter's existing operation boundary."""

from dataclasses import replace

from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.turns.graph import _Native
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


def read_latest_turn_facts(store, session_id, *, history_floor=0):
    """Return the session and its checked turns within the caller's native operation.

    These detached records are local data for one composition, not a reusable
    permission or a cache on the adapter. Every new operation acquires them anew.
    """
    store._owner(session_id)
    session = store._conversations.get_private_session(session_id, store._principal_scope)
    if session is None:
        raise PendingInputConflict("Personal conversation is unavailable.")
    require_conversation_metadata(
        session,
        creation=store._events.get_event(session.source_event_id),
        latest_field_events=store._conversations.latest_metadata_events(session_id),
    )
    if session.archived:
        raise PendingInputConflict("Personal conversation is archived.")
    active = store._personal_turns.active_for_conversation(session_id, **store._turn_args())
    if (None if active is None else active.turn_id) != session.active_turn_id:
        raise PendingInputConflict("Personal conversation activity projection differs.")
    if store._latest_accepted_turn_id(session_id) != session.latest_turn_id:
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
    return session, turns


def read_snapshot_facts(store, session_id):
    session, turns = store._latest_turn_facts(session_id)
    records = store.list(session_id)
    control, reviewed = store._control(session_id)
    newest = max(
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
