"""One callback-free readback for model start and settlement on every adapter."""

from importlib import import_module

from branespace.data_layer.agent_custody.currentness.parents import _FIELDS, _read
from branespace.data_layer.agent_custody.currentness.receipt_parts import (
    EVENT_GROUPS,
    receipt_parts,
)
from branespace.data_layer.agent_custody.turns.graph import (
    _EVENT_FIELDS,
    _PARTICIPANT_FIELDS,
    _RELATION_FIELDS,
)
from branespace.data_layer.transactions.fact_readers import (
    MAX_FACT_ROWS,
    installed_fact_components,
)
from branespace.data_layer.transactions.observations import detached, fixed_storage_acquisition
from branespace.data_layer.transactions.phase import read_history_pin, require_observation
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import ModelMoveReceiptFacts, ModelMoveReceiptRequest


def read_model_receipt(provider, request, *, dialect):
    if type(request) is not ModelMoveReceiptRequest:
        raise ValueError("Model receipt requires typed selectors.")
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    components = installed_fact_components(dialect)
    bound = len(request.expected_moves) + 110
    parts = receipt_parts(request, dialect=dialect)
    with fixed_storage_acquisition(
        provider, dialect=dialect, expected_history=history, single_statement=True,
    ) as session:
        if components.storage_acquire is not None:
            admission = components.storage_acquire(
                read=lambda sql, values: components.read(session._connection, sql, values),
                expected_history=history,
            )
        else:
            parts = (components.storage_parts(expected_history=history), *parts)
            admission = None
        sql, parameters = statement(parts, dialect=dialect, maximum_rows=bound + MAX_FACT_ROWS)
        records = _read(session._connection, sql, parameters, dialect=dialect, bound=bound + MAX_FACT_ROWS)
        if admission is None:
            admission = tuple(row for row in records if row["record_role"].startswith("storage_"))
        observed = components.storage_decode(admission, expected_identity=history.identity,
            expected_revision=provider.expected_revision, expected_history=history, cursor=None)
        require_observation(observed, identity=history.identity,
                            revision=provider.expected_revision, history=history)
        records = tuple(row for row in records if not row["record_role"].startswith("storage_"))
        result = _decode(records, request, dialect=dialect)
    return result


def _decode(records, request, *, dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.runtime.store import (
            job_from_row,
            move_from_row,
            run_from_row,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row
    else:
        runtime = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")
        job_from_row, move_from_row, run_from_row = runtime._job, runtime._move, runtime._run
        event_from_row = import_module(f"branespace.data_layer.{dialect}.substrate.events")._event
    grouped = {role: [] for role in ("job", "run", "move", *EVENT_GROUPS, "link", "relation", "participant")}
    for row in records:
        if row["record_role"] not in grouped:
            raise TransactionScopeError("Model receipt contains an unexpected owner.")
        grouped[row["record_role"]].append(row)

    def fields(row, role, names):
        return {name: row["mr_" + role + "_" + name] for name in names}

    parents = []
    for role, decode in (("job", job_from_row), ("run", run_from_row)):
        rows = grouped[role]
        if len(rows) > 1:
            raise TransactionScopeError("Model receipt has ambiguous parents.")
        parents.append(None if not rows else decode(fields(rows[0], role, _FIELDS[role])))
    moves = tuple(move_from_row(fields(row, "move", _FIELDS["move"]))
                  for row in sorted(grouped["move"], key=lambda row: row["record_position"]))
    events = tuple(tuple(event_from_row(fields(row, role, _EVENT_FIELDS))
                         for row in sorted(grouped[role], key=lambda row: row["record_position"]))
                   for role in EVENT_GROUPS)
    members = {}
    for row in sorted(grouped["participant"], key=lambda row: (row["record_key"], row["record_position"])):
        members.setdefault(row["record_key"], []).append(
            RelationParticipant(**fields(row, "participant", _PARTICIPANT_FIELDS)))
    relations = {}
    for row in grouped["relation"]:
        key = row["record_key"]
        participants = tuple(members.pop(key, ()))
        if key in relations or len(participants) > 5:
            raise TransactionScopeError("Model receipt has ambiguous relation evidence.")
        relations[key] = Relation(**fields(row, "relation", _RELATION_FIELDS), participants=participants)
    if members:
        raise TransactionScopeError("Model receipt has orphan participants.")
    links = {index: [] for index in range(len(request.targets))}
    for row in grouped["link"]:
        index, key = row["mr_link_target_position"], row["mr_link_id"]
        if type(index) is not int or index not in links or key not in relations or key in links[index]:
            raise TransactionScopeError("Model receipt has invalid reverse relations.")
        links[index].append(key)
    if set(relations) != {key for values in links.values() for key in values}:
        raise TransactionScopeError("Model receipt has uncorrelated relations.")
    return ModelMoveReceiptFacts(request, *parents, moves, *events, tuple(
        (*target, tuple(relations[key] for key in sorted(links[index])))
        for index, target in enumerate(request.targets)
    ))
