"""Personal queue transitions and readback shared by the four remote stores.

Concrete stores retain their native operation decorators, snapshot lifetimes,
candidate cursors and SQL. Each method remains in the concrete reader inventory.
"""

from contextlib import closing
from threading import get_ident

from branespace.data_layer.common.agent_custody.inputs import handoff
from branespace.data_layer.common.agent_custody.inputs.personal_reads import next_control
from branespace.data_layer.common.agent_custody.inputs.transitions import (
    acknowledge_state,
    prepare_state_write,
    write_state,
)
from branespace.data_layer.common.transactions import operation_fragment
from branespace.data_layer.common.transactions.observations import prompt_domain_command
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CONTROL_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
    require_pending_input_content,
    require_personal_input_change,
)
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def require_current(store):
    store._transactions.require_readable(store._connection)
    if store._readonly:
        if not store._reader_active or store._reader_thread != get_ident():
            raise TransactionScopeError("Personal queue reader requires its active snapshot.")
    else:
        store._transactions.require_active_for_connection(
            store._scope, connection=store._connection
        )
        store._transactions.require_writable(store._connection)
    handoff.require_participants(store)
    if store._operation_admission is not None:
        return store._operation_admission[0]
    require_local_scope(store._identities.read(), store._principal_scope)
    current = store._history.require_current(store._expected_history, scope=store._scope)
    if current.history_id != current.identity.history_id:
        raise PendingInputConflict("Personal queue requires initial Core history.")
    return current


def deleted(store, session_id, principal_scope, pending_input):
    store._require()
    principal_scope = store._principal_scope if principal_scope is None else principal_scope
    key = (session_id, principal_scope)
    cache = {} if store._operation_admission is None else store._operation_admission[2]
    if key in cache:
        return cache[key]
    deletion = store._deletions.get_owned(session_id, principal_scope)
    if deletion is None:
        cache[key] = False
        return False
    event = store._events.get_event(deletion.deletion_event_id)
    _, latest = store._history_pair(INPUT_EVENT, "session_id", session_id)
    row = pending_input()
    if (
        row is not None
        or store._branes.get_brane(session_id) is not None
        or (latest is not None and latest.sequence >= event.sequence)
    ):
        raise PendingInputConflict("Deleted personal queue graph cannot reappear.")
    cache[key] = True
    return True


def scalar_input(store, input_id, checked, relation_source):
    if checked is None:
        return None
    record, first, latest = checked
    store._history.require_fact_history(
        store._require().history_id,
        first.sequence,
        last_sequence=latest.sequence,
        scope=store._scope,
    )
    store._require_relation(input_id, "conversation", record.session_id, first.id)
    for key, value, role in (
        ("command_object_id", record.command_object_id, "content"),
        ("turn_id", record.turn_id, "turn"),
    ):
        if value is None:
            continue
        source = relation_source(key, value)
        relation_role = store._input_relation_role(source, latest, record, role)
        store._require_relation(input_id, relation_role, value, source.id)
        if role == "turn":
            turn = store.get_turn(value)
            if turn is None or turn.conversation_id != record.session_id:
                raise PendingInputConflict("Personal input turn belongs to another conversation.")
    return record


def has_work(candidates):
    with closing(candidates):
        for _ in candidates:
            return True
    return False


def recovery_sessions(store, candidates, adapter):
    selected_set = adapter.recovery_sessions(store, candidates)
    if selected_set is not NotImplemented:
        return selected_set
    selected = set()
    for input_id in candidates:
        validate_uuid("input_id", input_id)
        first, _ = store._history_pair(INPUT_EVENT, "input_id", input_id)
        if first is None:
            raise PendingInputConflict("Personal recovery input provenance is unavailable.")
        session_id = first.payload.get("session_id")
        record = handoff.recovery_input(store, session_id, input_id)
        if record is not None:
            selected.add(session_id)
    return tuple(sorted(selected))


def set_control(store, session_id, *, expected_revision, paused, reviewed_turn_id, project):
    value = next_control(
        store,
        session_id,
        expected_revision=expected_revision,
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
            project(
                store._connection,
                store._transactions,
                "conversation_input_controls",
                {
                    "session_id": session_id,
                    "revision": value["revision"],
                    "paused": int(paused),
                    "reviewed_turn_id": reviewed_turn_id,
                    "latest_event_id": event.id,
                    "history_id": store._require().history_id,
                },
                keys=("history_id", "session_id"),
            )
        return store.control(session_id)


def put(store, record, previous, content, *, capture_preserved_domains, project_input):
    store._owner(record.session_id)
    require_personal_input_change(record, previous)
    record = PendingInput(**to_json_compatible(record.payload()))
    if previous is not None:
        previous = PendingInput(**to_json_compatible(previous.payload()))
    require_pending_input_content(record, previous, content)
    if store.get(record.input_id) != previous:
        raise PendingInputConflict("Personal input changed. Refresh before editing.")
    if previous is None and len(store.list(record.session_id)) >= MAX_PENDING_INPUTS:
        raise PendingInputConflict("Personal queue is full.")
    if record.target_turn_id is not None:
        target = store.get_turn(record.target_turn_id)
        if target is None or target.conversation_id != record.session_id:
            raise PendingInputConflict("Steering target belongs to another conversation.")
    preserved = capture_preserved_domains(store)
    group_links = (
        previous is None and bool(preserved) and store._input_reads.group_creation_links(store)
    )
    state_event = prepare_state_write(store, record, previous, content, preserved)
    with operation_fragment(store._transactions, store._atomic):
        if state_event is not None:
            with repository_write(store, store._scope, prompt_unchanged=preserved):
                write_state(store, record, previous, state_event)
            return acknowledge_state(store, record, previous, state_event)
        with repository_write(store, store._scope, prompt_unchanged=preserved):
            event, graph_written, published, input_written, capture = store._append_input_graph(
                record,
                previous,
                grouped=group_links,
                content=content,
            )
        phase = store._transactions._storage_phase
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )

        verify_capture = input_written and fixed_writer_reads_excluded(phase.session)
        cut = phase.read_checkpoint(store._scope) if verify_capture else None
        if content is not None:
            # This exact personal envelope was detached and checked above.
            # Only its fixed content/snapshot writers inherit these domains.
            with prompt_domain_command(
                store._transactions,
                preserved=preserved,
                fragments=(store._content, store._commands, store._steering),
            ):
                if record.mode == "steer":
                    store._steering.publish(
                        brane_id=record.input_id, raw=content, scope=store._scope
                    )
                elif published is not None:
                    kwargs = {"capture": capture} if verify_capture and capture is not None else {}
                    store._commands.capture_published(
                        brane_id=record.input_id,
                        stored=published,
                        raw=content,
                        scope=store._scope,
                        **kwargs,
                    )
                else:
                    store._commands.publish(
                        brane_id=record.input_id, raw=content, scope=store._scope
                    )
        if input_written:
            # A hit in normalized command capture is read-only. An unknown
            # or newly written command takes the original current readback.
            if verify_capture and phase.read_checkpoint(store._scope) == cut:
                return record
            return store.get(record.input_id)
        with repository_write(store, store._scope, prompt_unchanged=preserved):
            if not graph_written:
                store._write_input_links(record, previous, event.id, grouped=group_links)
            project_input(store, record, previous, event)
        return store.get(record.input_id)


def run_turn(store, run_id, rows):
    if len(rows) > 1:
        raise PendingInputConflict("Run has conflicting personal turns.")
    turn = None if not rows else store.get_turn(rows[0]["turn_id"])
    if rows and (turn is None or turn.run_id != run_id):
        raise PendingInputConflict("Run turn projection is unavailable.")
    return turn
