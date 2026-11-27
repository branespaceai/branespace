"""Append and advance one sequential Move inside its already admitted writer."""

from dataclasses import replace
from uuid import uuid4

from branespace.data_layer.common.agent_custody.graph_sets.events import _ordered_values
from branespace.data_layer.common.agent_custody.graph_sets.write import _graph_rows, _value_rows
from branespace.data_layer.common.agent_custody.model_start.events import start_events
from branespace.data_layer.common.agent_custody.terminal.runtime_batch import (
    _NOW,
    _json,
    read_receipt,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.extensions.runtime import (
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Move,
    MoveState,
    Run,
    RunState,
    require_non_empty,
    validate_move_transition,
    validate_payload,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import (
    move_creation_payload,
    move_transition_payload,
)


def write_move(
    writer, *, run, ordinal, move_type, payload, actor_id, target, current=None, start_command=None
):
    if (
        type(run) is not Run
        or run.state is not RunState.RUNNING
        or type(ordinal) is not int
        or ordinal < 1
    ):
        raise TransactionScopeError("Sequential Move requires its running parent and ordinal.")
    move_type = require_non_empty("move_type", move_type)
    validate_payload(payload)
    payload = to_json_compatible(payload)
    actor_id = validate_optional_actor_id(actor_id)
    creating = current is None
    if creating:
        if target is not MoveState.RUNNING:
            raise TransactionScopeError("A new sequential Move must start running.")
        identity, prior = str(uuid4()), MoveState.PENDING
    else:
        if (
            type(current) is not Move
            or current.run_id != run.id
            or current.sequence != ordinal
            or current.state is not MoveState.RUNNING
            or current.move_type != move_type
            or to_json_compatible(current.payload) != payload
        ):
            raise TransactionScopeError("Move settlement differs from its running input.")
        identity, prior = current.id, current.state
    validate_move_transition(prior, target)
    kinds = [
        (MOVE_STATE_CHANGED_EVENT_TYPE, move_transition_payload(identity, run.id, prior, target))
    ]
    if creating:
        kinds.insert(
            0,
            (
                MOVE_CREATED_EVENT_TYPE,
                move_creation_payload(identity, run.id, ordinal, move_type, prior, payload),
            ),
        )
    expected = [
        dict(event_type=kind, source=RUNTIME_EVENT_SOURCE, actor_id=actor_id, payload=fields)
        for kind, fields in kinds
    ]
    if start_command is not None:
        if not creating:
            raise TransactionScopeError("A settled Move cannot record another intent.")
        selection_id = str(uuid4())
        expected.extend(start_events(start_command, identity, selection_id))
    events = _ordered_values(
        writer.dialect, expected, {(e["event_type"], e["source"]) for e in expected}
    )
    if events is None:
        return NotImplemented
    if start_command is not None:
        events = (*events[:2], (selection_id, *events[2][1:]), *events[3:])
    values = dict(
        job_id=run.job_id,
        run_id=run.id,
        move_id=identity,
        ordinal=ordinal,
        prior=prior.value,
        target=target.value,
    )
    if creating:
        values.update(move_type=move_type, move_payload=_json(payload))
    if writer.dialect in {"sqlite", "mysql"}:
        document = _json(dict(values, events=[list(event) for event in events]))
        if writer.dialect == "sqlite":
            writer.connection.execute(
                "INSERT INTO sequential_move_commands(command) VALUES (?)", (document,)
            ).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(writer.connection, "CALL core_sequential_move(%s)", (document,))
    else:
        _server_move(writer, values, events, creating)
    returned = [] if start_command is not None else None
    _, actual_run, actual = read_receipt(
        writer,
        (run.job_id, run.id, identity),
        events=events,
        expected=expected,
        returned_events=returned,
    )
    if (
        actual_run != run
        or actual.sequence != ordinal
        or actual.move_type != move_type
        or actual.state is not target
        or to_json_compatible(actual.payload) != payload
        or (
            current is not None
            and replace(actual, state=prior, updated_at=current.updated_at) != current
        )
    ):
        raise TransactionScopeError("Sequential Move differs from its committed rows.")
    return actual if returned is None else (actual, *returned[2:])


def _server_move(writer, values, events, creating):
    native = _Native(writer.dialect)
    b, t = native.bind, native.table
    parent = f"r.id={b('run_id')} AND r.job_id={b('job_id')} AND r.state='running'"
    mutations = []
    if creating:
        mutations.append(
            f"INSERT INTO {t('moves')} (id,run_id,sequence,move_type,state,payload_json) "
            f"SELECT {b('move_id')},r.id,{b('ordinal')},{b('move_type')},'pending',{b('move_payload')} "
            f"FROM {t('runs')} r WHERE {parent} AND {b('ordinal')}="
            f"(SELECT COALESCE(MAX(m.sequence),0)+1 FROM {t('moves')} m WHERE m.run_id=r.id)"
        )
    mutations.append(
        f"UPDATE {t('moves')} SET state={b('target')},updated_at={_NOW[writer.dialect]} "
        f"WHERE id={b('move_id')} AND run_id={b('run_id')} AND sequence={b('ordinal')} "
        f"AND state={b('prior')} AND EXISTS (SELECT 1 FROM {t('runs')} r WHERE {parent})"
    )
    columns = ("id", "event_type", "actor_id", "source", "payload_json")
    inserts, parameters, clobs = [], dict(values), ["move_payload"] if creating else []
    for i, event in enumerate(events):
        keys = tuple(f"e{i}_{name}" for name in columns)
        parameters.update(zip(keys, event, strict=True))
        inserts.append(
            f"INSERT INTO {t('events')} ({','.join(columns)}) SELECT "
            + ",".join(b(k) for k in keys)
        )
        clobs.append(keys[-1])
    if writer.dialect == "postgresql":
        # A second top-level statement sees the pending row allocated by the first.
        for index, mutation in enumerate(mutations):
            group = events[index:] if index == len(mutations) - 1 else events[index : index + 1]
            source, bindings = _value_rows(
                writer, "evt", ("ordinal", *columns), [(i, *event) for i, event in enumerate(group)]
            )
            names = ",".join(columns)
            query = (
                f"WITH changed AS ({mutation} RETURNING id),facts(ordinal,{names}) AS ({source}) "
                f"INSERT INTO events ({names}) SELECT {names} FROM facts "
                "WHERE EXISTS (SELECT 1 FROM changed) ORDER BY ordinal RETURNING id"
            )
            rows = _graph_rows(writer, query, dict(values, **bindings))
            if len(rows) != len(group) or {row["id"] for row in rows} != {
                event[0] for event in group
            }:
                raise TransactionScopeError("Sequential Move lost its conditional write.")
        return
    from branespace.data_layer.common.agent_custody.terminal.runtime_batch import _server_batch

    operations = []
    for index, insert in enumerate(inserts):
        if index < len(mutations):
            operations.append(mutations[index])
        operations.append(insert + (" FROM dual" if writer.dialect == "oracle" else ""))
    _server_batch(writer, operations, parameters, clobs=tuple(clobs))
