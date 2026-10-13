"""Native bounded SQLServer facts for a failed model tail."""

import json

from pyodbc import Connection

from branespace.data_layer.sqlserver.computer.quarantine import SQLServerComputerQuarantineReader
from branespace.data_layer.sqlserver.computer.terminal_reads import (
    SQLServerSequentialComputerApprovalReader,
)
from branespace.data_layer.sqlserver.database.event_queries import identity_facts
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.extensions.runtime import SQLServerRuntimeStore, _move
from branespace.data_layer.sqlserver.sequential.delegations import (
    SQLServerSequentialRunDelegationStore,
)
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    pending_computer_approval_matches_root,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.tools.inspection import (
    SequentialInspectionRows,
    SequentialInspectionVocabulary,
    SequentialMoveFactRows,
)

from .shape import _move_aggregate, _outer_shape_is_valid, _require_move_aggregate

_EVENT_COLUMNS = "sequence, id, event_type, actor_id, source, payload_json, created_at"


class SQLServerSequentialDiagnosticReader:
    def __init__(self, database, transactions):
        self._db, self._transactions = (database, transactions)

    def read_failed_model_tail(self, *, job_id, vocabulary):
        if type(vocabulary) is not SequentialInspectionVocabulary:
            raise TypeError("sequential inspection vocabulary must be exact.")
        connection = self._db
        self._transactions.require_readable(connection)
        runtime = SQLServerRuntimeStore(connection, self._transactions)
        job = runtime.get_job(job_id)
        if job is None:
            return None
        runs = runtime.read_runs_for_job(job_id=job_id, limit=2)
        if len(runs) != 1:
            raise ValueError("sequential Job must own exactly one Run.")
        run = runs[0]
        delegation_id = job.payload.get("delegation_id")
        if type(delegation_id) is not str:
            raise ValueError("sequential Job metadata lacks its delegation id.")
        delegation_store = SQLServerSequentialRunDelegationStore(
            connection, transactions=self._transactions
        )
        delegation = delegation_store.get(delegation_id)
        prefix = delegation_store.get_move_prefix(run.id)
        if delegation is None or prefix is None:
            raise ValueError("sequential lifecycle root is incomplete.")
        if (
            delegation.scope.job_id != job.id
            or delegation.scope.run_id != run.id
            or prefix.delegation_id != delegation.delegation_id
            or (prefix.run_id != run.id)
        ):
            raise ValueError("sequential lifecycle root is contradictory.")
        aggregate = _move_aggregate(
            connection, run_id=run.id, projected_total=prefix.move_count, vocabulary=vocabulary
        )
        _require_move_aggregate(aggregate, prefix=prefix)
        total = aggregate["total"]
        tail_move = runtime.get_move(prefix.last_move_id or "")
        if (
            tail_move is None
            or tail_move.state is not MoveState.FAILED
            or tail_move.move_type != vocabulary.model_move_type
        ):
            return None
        tail = _model_tail_rows(
            connection, self._transactions, move=tail_move, vocabulary=vocabulary
        )
        success = _events_for_json_identity(
            connection,
            event_types=(vocabulary.invocation_trace_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        closures = _events_for_json_identity(
            connection,
            event_types=(
                vocabulary.failure_closure_event_type,
                vocabulary.cancellation_closure_event_type,
            ),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        claims = _events_for_json_identity(
            connection,
            event_types=(vocabulary.observation_claim_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        observation_terminals = _events_for_json_identity(
            connection,
            event_types=(vocabulary.observation_terminal_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        observation_memory = _referenced_observation_memory_events(
            connection, terminals=observation_terminals
        )
        outer_shape = _outer_shape_is_valid(
            connection,
            run_id=run.id,
            invocation_id=delegation.scope.invocation_id,
            aggregate=aggregate,
            vocabulary=vocabulary,
        )
        lock_id = delegation.scope.payload["physical_resource_lock_id"]
        quarantined = (
            lock_id
            in SQLServerComputerQuarantineReader(
                connection, self._transactions
            ).list_quarantining_physical_resource_lock_ids()
        )
        pending_approval = SQLServerSequentialComputerApprovalReader(
            connection, transactions=self._transactions
        ).get_nonterminal_for_run(run.id)
        if pending_approval is not None and (
            not pending_computer_approval_matches_root(
                pending_approval,
                job=job,
                run=run,
                delegation=delegation,
                next_callback_ordinal=total + 1,
            )
        ):
            raise ValueError("pending computer approval lineage is contradictory.")
        pending_affinity = (None, None)
        if pending_approval is not None:
            pending_affinity = (
                pending_approval.payload["worker_generation_id"],
                pending_approval.payload["presenter_session_id"],
            )
        return SequentialInspectionRows(
            job=job,
            run=run,
            delegation=delegation,
            observed_total=total,
            completed_prefix_count=aggregate["completed"],
            completed_computer_count=aggregate["completed_computer_moves"],
            running_computer_count=aggregate["running_computer_moves"],
            page=(),
            tail=tail,
            next_after_sequence=None,
            success_events=success,
            closure_events=closures,
            observation_claim_events=claims,
            observation_terminal_events=observation_terminals,
            observation_memory_events=observation_memory,
            outer_shape_valid=outer_shape,
            resource_quarantined=quarantined,
            pending_computer_approval_id=None
            if pending_approval is None
            else pending_approval.approval_id,
            pending_computer_approval_state=None
            if pending_approval is None
            else pending_approval.state.value,
            pending_computer_approval_worker_generation_id=pending_affinity[0],
            pending_computer_approval_presenter_session_id=pending_affinity[1],
        )


def _model_tail_rows(connection, transactions, *, move, vocabulary):
    prior_count = _prior_computer_move_count(
        connection,
        run_id=move.run_id,
        sequence=move.sequence,
        computer_move_type=vocabulary.computer_move_type,
    )
    outer = _events_for_json_identity(
        connection,
        event_types=(vocabulary.model_selection_event_type, vocabulary.model_intent_event_type),
        json_field="move_id",
        value=move.id,
        limit=3,
    )
    children = {
        event.payload.get("child_model_invocation_id")
        for event in outer
        if event.event_type == vocabulary.model_intent_event_type
        and type(event.payload.get("child_model_invocation_id")) is str
    }
    child_facts = tuple(
        event
        for child in children
        for event in _events_for_json_identity(
            connection,
            event_types=(
                vocabulary.model_started_event_type,
                *vocabulary.model_terminal_event_types,
                vocabulary.invocation_trace_event_type,
            ),
            json_field="invocation_id",
            value=child,
            limit=4,
        )
    )
    relations = SQLServerRelationStore(connection, transactions).list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(vocabulary.model_relation_type,),
        limit=2,
    )
    recall = _prior_recall_move(connection, outer=outer, sequence=move.sequence)
    return SequentialMoveFactRows(move, (*outer, *child_facts), relations, recall, prior_count)


def _events_for_json_identity(
    connection: Connection, *, event_types: tuple[str, ...], json_field: str, value: str, limit: int
) -> tuple[Event, ...]:
    if json_field not in {"invocation_id", "move_id", "parent_operation_id"}:
        raise ValueError("unsupported event identity field.")
    return identity_facts(connection, event_types, json_field, value, first=True, limit=limit)


def _events_by_ids(connection: Connection, event_ids: tuple[str, ...]) -> tuple[Event, ...]:
    if not event_ids:
        return ()
    records = native_rows(
        connection,
        (
            "SELECT * FROM events WHERE id IN (SELECT identity FROM (SELECT j.[value] AS "
            "identity FROM OPENJSON(%(identities)s) j) AS derived_0) ORDER BY sequence"
        ),
        {"identities": json.dumps(event_ids)},
    )
    return tuple(_event(record) for record in records)


def _referenced_observation_memory_events(
    connection: Connection, *, terminals: tuple[Event, ...]
) -> tuple[Event, ...]:
    ids = tuple(
        event_id
        for terminal in terminals
        for event_id in (
            terminal.payload.get("memory_intent_event_id"),
            terminal.payload.get("memory_outcome_event_id"),
        )
        if type(event_id) is str
    )
    return _events_by_ids(connection, tuple(dict.fromkeys(ids)))


def _prior_recall_move(
    connection: Connection, *, outer: tuple[Event, ...], sequence: int
) -> Move | None:
    ids = {
        event.payload.get("memory_recall_move_id")
        for event in outer
        if event.payload.get("memory_recall_move_id") is not None
    }
    if len(ids) != 1:
        return None
    recall_id = next(iter(ids))
    if type(recall_id) is not str:
        return None
    row = native_row(
        connection,
        (
            "SELECT id, run_id, sequence, move_type, state, payload_json, created_at, "
            "updated_at FROM moves WHERE id = %(1)s AND sequence < %(2)s"
        ),
        native_bindings((recall_id, sequence)),
    )
    return None if row is None else _move(row)


def _prior_computer_move_count(
    connection: Connection, *, run_id: str, sequence: int, computer_move_type: str
) -> int:
    row = native_row(
        connection,
        (
            "SELECT COUNT(*) AS total FROM moves WHERE run_id = %(1)s AND sequence < %(2)s "
            "AND (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(3)s)"
            " THEN 0 WHEN move_type IS NULL OR %(3)s IS NULL THEN NULL ELSE 1 END)=0"
        ),
        native_bindings((run_id, sequence, computer_move_type)),
    )
    if row is None or type(row["total"]) is not int or row["total"] < 0:
        raise ValueError("prior computer Move count is unavailable.")
    return row["total"]
