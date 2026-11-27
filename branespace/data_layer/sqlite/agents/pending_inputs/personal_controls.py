"""Current personal queue controls projected from verified canonical history."""

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CONTROL_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_SOURCE,
    PendingInputConflict,
)


def read_control(store, session_id):
    store._owner(session_id)
    current = store._require()
    default = dict(session_id=session_id, revision=0, paused=False, reviewed_turn_id=None)
    row = store._connection.execute(
        "SELECT * FROM conversation_input_controls WHERE session_id = ?", (session_id,)
    ).fetchone()
    _, latest = store._history_pair(CONTROL_EVENT, "session_id", session_id)
    if row is None and latest is None:
        return default, current.transition_sequence or 0
    if row is None or latest is None:
        raise PendingInputConflict("Personal control projection is unavailable.")
    historical = store._history.fact_history(latest.sequence, scope=store._scope)
    first_row = store._connection.execute(
        "SELECT * FROM events WHERE event_type = ? "
        "AND json_extract(payload_json, '$.session_id') = ? AND sequence > ? "
        "ORDER BY sequence LIMIT 1",
        (CONTROL_EVENT, session_id, historical.transition_sequence or 0),
    ).fetchone()
    first = event_from_row(first_row)
    store._history.require_fact_history(
        historical.history_id, first.sequence, last_sequence=latest.sequence, scope=store._scope
    )
    value = {key: row[key] for key in ("session_id", "revision", "paused", "reviewed_turn_id")}
    value["paused"] = bool(value["paused"])
    canonical = dict(latest.payload)
    fallback = historical.history_id if historical.transition_sequence is None else None
    fact_history = canonical.pop("history_id", fallback)
    if (
        fact_history != historical.history_id
        or first.payload.get("history_id", fallback) != historical.history_id
        or first.source != INPUT_SOURCE
        or first.actor_id != "local.node.operator"
        or latest.source != INPUT_SOURCE
        or latest.actor_id != "local.node.operator"
        or latest.id != row["latest_event_id"]
        or canonical != value
        or type(latest.payload.get("paused")) is not bool
        or type(latest.payload.get("revision")) is not int
        or latest.payload["revision"] < 1
        or first.payload.get("revision") != 1
    ):
        raise PendingInputConflict("Personal controls contradict canonical facts.")
    if value["reviewed_turn_id"] is not None:
        turn = store.get_turn(value["reviewed_turn_id"])
        if (
            turn is None
            or turn.conversation_id != session_id
            or not (historical.transition_sequence or 0)
            < turn.accepted_event_sequence
            < latest.sequence
        ):
            raise PendingInputConflict("Personal control turn is unavailable.")
    if historical.history_id != current.history_id:
        # The single mutable control row remains a projection of its last fact.
        # A historical pause/review neither controls current work nor mints a fact.
        return default, current.transition_sequence
    return value, latest.sequence


def write_control(store, session_id, *, expected_revision, paused, reviewed_turn_id=None):
    previous = store.control(session_id)
    if (
        type(expected_revision) is not int
        or expected_revision != previous["revision"]
        or type(paused) is not bool
    ):
        raise PendingInputConflict("Personal controls changed. Refresh before editing.")
    if reviewed_turn_id is not None:
        turn = store._personal_turns.require_personal_turn(reviewed_turn_id, **store._turn_args())
        if turn.conversation_id != session_id:
            raise PendingInputConflict("Reviewed turn is outside this conversation.")
    value = dict(
        session_id=session_id,
        revision=expected_revision + 1,
        paused=paused,
        reviewed_turn_id=reviewed_turn_id,
    )
    with store._atomic():
        with repository_write(store, store._scope, prompt_unchanged=("catalog", "authorization")):
            event = store._events.append(
                event_type=CONTROL_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload={**value, "history_id": store._require().history_id},
            )
            store._connection.execute(
                "INSERT INTO conversation_input_controls (session_id,revision,paused,reviewed_turn_id,latest_event_id) "
                "VALUES (?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET revision=excluded.revision, "
                "paused=excluded.paused, reviewed_turn_id=excluded.reviewed_turn_id, "
                "latest_event_id=excluded.latest_event_id",
                (session_id, value["revision"], int(paused), reviewed_turn_id, event.id),
            )
        return store.control(session_id)
