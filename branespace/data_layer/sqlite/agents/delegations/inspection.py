"""Bounded read-only SQLite evidence for sequential agent Run inspection."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.inspection_prefix_validation import (
    SQLiteSequentialInspectionVocabulary as SQLiteSequentialInspectionVocabulary,
)
from branespace.data_layer.sqlite.agents.delegations.inspection_prefix_validation import (
    _outer_shape_is_valid,
    validate_full_prefix_in_bounded_chunks,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_inspection_integrity import (
    sequential_resource_is_quarantined,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.runtime.store import (
    SQLiteRuntimeStore,
    move_from_row,
    run_from_row,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    pending_computer_approval_matches_root,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState, Run
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.ports.tools.inspection import (
    SequentialInspectionRows as SQLiteSequentialInspectionRows,
)
from branespace.kernel.ports.tools.inspection import SequentialInspectionVocabulary
from branespace.kernel.ports.tools.inspection import (
    SequentialMoveFactRows as SQLiteSequentialMoveFactRows,
)

SQLITE_SEQUENTIAL_INSPECTION_MAX_PAGE_SIZE = 256
_SIGNED_64_MAX = (1 << 63) - 1
_EVENT_COLUMNS = "sequence, id, event_type, actor_id, source, payload_json, created_at"


class SQLiteSequentialInspectionReadError(RuntimeError):
    """The coherent read could not be completed."""


class SQLiteSequentialInspectionStructuralError(RuntimeError):
    """Readable durable rows contradict the sequential lifecycle grammar."""


class _SQLiteSequentialInspectionRowsReader:
    __slots__ = ("_vocabulary",)

    def __init__(self, vocabulary):
        self._vocabulary = vocabulary

    def read_in_transaction(
        self,
        connection: sqlite3.Connection,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
        move_chunk_validator: Callable[..., None] | None = None,
    ) -> SQLiteSequentialInspectionRows | None:
        """Read within a caller-owned transaction; the caller translates errors."""
        if (
            not isinstance(native_sqlite_connection(connection), sqlite3.Connection)
            or not connection.in_transaction
        ):
            raise SQLiteSequentialInspectionReadError(
                "sequential inspection requires an active caller transaction."
            )
        _require_bounds(after_sequence=after_sequence, page_limit=page_limit)
        runtime = SQLiteRuntimeStore(connection)
        job = runtime.get_job(job_id)
        if job is None:
            return None
        runs = _runs_for_job(connection, job_id)
        if len(runs) != 1:
            raise SQLiteSequentialInspectionStructuralError(
                "sequential Job must own exactly one Run."
            )
        run = runs[0]
        delegation_id = job.payload.get("delegation_id")
        if type(delegation_id) is not str:
            raise SQLiteSequentialInspectionStructuralError(
                "sequential Job metadata lacks its delegation id."
            )
        delegation_store = SQLiteSequentialRunDelegationStore(connection)
        delegation = delegation_store.get(delegation_id)
        prefix = delegation_store.get_move_prefix(run.id)
        if delegation is None or prefix is None:
            raise SQLiteSequentialInspectionReadError("sequential lifecycle root is incomplete.")
        if (
            delegation.scope.job_id != job.id
            or delegation.scope.run_id != run.id
            or prefix.delegation_id != delegation.delegation_id
            or prefix.run_id != run.id
        ):
            raise SQLiteSequentialInspectionStructuralError(
                "sequential lifecycle root is contradictory."
            )
        aggregate = _move_aggregate(
            connection,
            run_id=run.id,
            projected_total=prefix.move_count,
            vocabulary=self._vocabulary,
        )
        _require_move_aggregate(aggregate, prefix=prefix)
        total = aggregate["total"]
        if move_chunk_validator is not None:
            validate_full_prefix_in_bounded_chunks(
                connection,
                job=job,
                delegation=delegation,
                run_id=run.id,
                invocation_id=delegation.scope.invocation_id,
                total=total,
                chunk_size=SQLITE_SEQUENTIAL_INSPECTION_MAX_PAGE_SIZE,
                fact_loader=lambda **values: self._fact_rows(connection, **values),
                validator=move_chunk_validator,
            )
        page_moves = _page_moves(
            connection,
            run_id=run.id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        cache: dict[str, SQLiteSequentialMoveFactRows] = {}
        page = tuple(
            self._fact_rows(
                connection,
                move=move,
                invocation_id=delegation.scope.invocation_id,
                cache=cache,
            )
            for move in page_moves
        )
        tail_move = None
        if total and aggregate["tail_state"] in {MoveState.RUNNING.value, MoveState.FAILED.value}:
            tail_move = runtime.get_move(prefix.last_move_id or "")
            if tail_move is None:
                raise SQLiteSequentialInspectionStructuralError("sequential Move tail is missing.")
        tail = (
            None
            if tail_move is None
            else self._fact_rows(
                connection,
                move=tail_move,
                invocation_id=delegation.scope.invocation_id,
                cache=cache,
            )
        )
        last_page_sequence = None if not page_moves else page_moves[-1].sequence
        next_after = (
            last_page_sequence
            if last_page_sequence is not None and last_page_sequence < total
            else None
        )
        success = _events_for_json_identity(
            connection,
            event_types=(self._vocabulary.invocation_trace_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        closures = _events_for_json_identity(
            connection,
            event_types=(
                self._vocabulary.failure_closure_event_type,
                self._vocabulary.cancellation_closure_event_type,
            ),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        claims = _events_for_json_identity(
            connection,
            event_types=(self._vocabulary.observation_claim_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        observation_terminals = _events_for_json_identity(
            connection,
            event_types=(self._vocabulary.observation_terminal_event_type,),
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )
        observation_memory = _referenced_observation_memory_events(
            connection,
            terminals=observation_terminals,
        )
        outer_shape = _outer_shape_is_valid(
            connection,
            run_id=run.id,
            invocation_id=delegation.scope.invocation_id,
            aggregate=aggregate,
            vocabulary=self._vocabulary,
        )
        lock_id = delegation.scope.payload["physical_resource_lock_id"]
        quarantined = sequential_resource_is_quarantined(
            connection,
            physical_lock_id=lock_id,
        )
        pending_approval = SQLiteSequentialComputerOperationApprovalStore(
            connection
        ).get_nonterminal_for_run(run.id)
        if pending_approval is not None and not pending_computer_approval_matches_root(
            pending_approval,
            job=job,
            run=run,
            delegation=delegation,
            next_callback_ordinal=total + 1,
        ):
            raise SQLiteSequentialInspectionStructuralError(
                "pending computer approval lineage is contradictory."
            )
        pending_affinity = (None, None)
        if pending_approval is not None:
            pending_affinity = (
                pending_approval.payload["worker_generation_id"],
                pending_approval.payload["presenter_session_id"],
            )
        return SQLiteSequentialInspectionRows(
            job=job,
            run=run,
            delegation=delegation,
            observed_total=total,
            completed_prefix_count=aggregate["completed"],
            completed_computer_count=aggregate["completed_computer_moves"],
            running_computer_count=aggregate["running_computer_moves"],
            page=page,
            tail=tail,
            next_after_sequence=next_after,
            success_events=success,
            closure_events=closures,
            observation_claim_events=claims,
            observation_terminal_events=observation_terminals,
            observation_memory_events=observation_memory,
            outer_shape_valid=outer_shape,
            resource_quarantined=quarantined,
            pending_computer_approval_id=(
                None if pending_approval is None else pending_approval.approval_id
            ),
            pending_computer_approval_state=(
                None if pending_approval is None else pending_approval.state.value
            ),
            pending_computer_approval_worker_generation_id=pending_affinity[0],
            pending_computer_approval_presenter_session_id=pending_affinity[1],
        )

    def _fact_rows(
        self,
        connection: sqlite3.Connection,
        *,
        move: Move,
        invocation_id: str,
        cache: dict[str, SQLiteSequentialMoveFactRows],
    ) -> SQLiteSequentialMoveFactRows:
        cached = cache.get(move.id)
        if cached is not None:
            return cached
        vocabulary = self._vocabulary
        prior_computer_count = _prior_computer_move_count(
            connection,
            run_id=move.run_id,
            sequence=move.sequence,
            computer_move_type=vocabulary.computer_move_type,
        )
        computer_operation = None
        computer_reservation_identity = None
        if move.move_type == vocabulary.memory_move_type:
            events = _memory_recall_events_for_parent(
                connection,
                vocabulary=vocabulary,
                parent_operation_id=invocation_id,
                limit=3,
            )
            relation_types = (vocabulary.memory_relation_type,)
            prior_recall = None
        elif move.move_type == vocabulary.model_move_type:
            outer = _events_for_json_identity(
                connection,
                event_types=(
                    vocabulary.model_selection_event_type,
                    vocabulary.model_intent_event_type,
                ),
                json_field="move_id",
                value=move.id,
                limit=3,
            )
            child_ids = {
                event.payload.get("child_model_invocation_id")
                for event in outer
                if event.event_type == vocabulary.model_intent_event_type
                and type(event.payload.get("child_model_invocation_id")) is str
            }
            child = tuple(
                event
                for child_id in child_ids
                for event in _events_for_json_identity(
                    connection,
                    event_types=(
                        vocabulary.model_started_event_type,
                        *vocabulary.model_terminal_event_types,
                        vocabulary.invocation_trace_event_type,
                    ),
                    json_field="invocation_id",
                    value=child_id,
                    limit=4,
                )
            )
            events = (*outer, *child)
            relation_types = (vocabulary.model_relation_type,)
            prior_recall = _prior_recall_move(connection, outer=outer, sequence=move.sequence)
        elif move.move_type == vocabulary.computer_move_type:
            events = _events_for_json_identity(
                connection,
                event_types=(
                    vocabulary.computer_intent_event_type,
                    vocabulary.computer_terminal_event_type,
                ),
                json_field="move_id",
                value=move.id,
                limit=3,
            )
            intent_operation_ids = {
                event.payload.get("operation_id")
                for event in events
                if event.event_type == vocabulary.computer_intent_event_type
                and type(event.payload.get("operation_id")) is str
            }
            if len(intent_operation_ids) == 1:
                operation_id = next(iter(intent_operation_ids))
                computer_store = SQLiteSequentialRunComputerExecutionStore(connection)
                computer_operation = computer_store.get_operation(operation_id)
                if computer_operation is not None:
                    reservation = computer_store.get_physical_resource_reservation(
                        computer_operation.payload["physical_resource_lock_id"]
                    )
                    computer_reservation_identity = (
                        None
                        if reservation is None
                        else (reservation.operation_schema_id, reservation.operation_id)
                    )
            relation_types = (vocabulary.computer_relation_type,)
            prior_recall = None
        elif move.move_type == COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE:
            events = _events_for_json_identity(
                connection,
                event_types=(ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE),
                json_field="move_id",
                value=move.id,
                limit=3,
            )
            relation_types = (ACQUISITION_RELATION_TYPE,)
            prior_recall = None
        elif move.move_type in {
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
        }:
            intents = _events_for_json_identity(
                connection,
                event_types=(vocabulary.native_tool_intent_event_type,),
                json_field="move_id",
                value=move.id,
                limit=2,
            )
            traces = _events_for_json_identity(
                connection,
                event_types=(vocabulary.invocation_trace_event_type,),
                json_field="invocation_id",
                value=move.id,
                limit=2,
            )
            events = (*intents, *traces)
            relation_types = (vocabulary.native_tool_relation_type,)
            prior_recall = None
        else:
            raise SQLiteSequentialInspectionStructuralError(
                "sequential Move type is not admitted in this slice."
            )
        relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
            target_type="move",
            target_id=move.id,
            relation_types=relation_types,
            limit=2,
        )
        result = SQLiteSequentialMoveFactRows(
            move=move,
            events=tuple(events),
            relations=relations,
            prior_recall_move=prior_recall,
            prior_computer_move_count=prior_computer_count,
            computer_operation=computer_operation,
            computer_reservation_identity=computer_reservation_identity,
        )
        cache[move.id] = result
        return result


class SQLiteSequentialInspectionReader(_SQLiteSequentialInspectionRowsReader):
    """Open an existing database afresh and return one coherent bounded read."""

    __slots__ = ("_database_path",)

    def __init__(
        self,
        database_path: Path,
        *,
        vocabulary: SQLiteSequentialInspectionVocabulary,
    ) -> None:
        if not isinstance(database_path, Path):
            raise TypeError("database_path must be a path.")
        if type(vocabulary) is not SQLiteSequentialInspectionVocabulary:
            raise TypeError("vocabulary must be exact SQLite inspection vocabulary.")
        self._database_path = database_path.expanduser().resolve()
        self._vocabulary = vocabulary

    def read(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
        move_chunk_validator: Callable[..., None] | None = None,
    ) -> SQLiteSequentialInspectionRows | None:
        _require_bounds(after_sequence=after_sequence, page_limit=page_limit)
        connection: sqlite3.Connection | None = None
        try:
            connection = connect_readonly_database(self._database_path)
            connection.execute("BEGIN")
            rows = self.read_in_transaction(
                connection,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                move_chunk_validator=move_chunk_validator,
            )
            connection.execute("ROLLBACK")
            return rows
        except SQLiteSequentialInspectionStructuralError:
            _rollback_no_raise(connection)
            raise
        except SQLiteSequentialInspectionReadError:
            _rollback_no_raise(connection)
            raise
        except (TypeError, ValueError, RuntimeError) as exc:
            _rollback_no_raise(connection)
            if _caused_by_read_failure(exc):
                raise SQLiteSequentialInspectionReadError(
                    "sequential inspection snapshot could not be read."
                ) from exc
            raise SQLiteSequentialInspectionStructuralError(
                "sequential inspection rows are malformed."
            ) from exc
        except (OSError, sqlite3.Error, OverflowError) as exc:
            _rollback_no_raise(connection)
            raise SQLiteSequentialInspectionReadError(
                "sequential inspection snapshot could not be read."
            ) from exc
        finally:
            if connection is not None:
                connection.close()


class SQLiteSequentialDiagnosticReader:
    """Reuse native bounded queries on the selected session's exact connection."""

    def __init__(self, database, transactions):
        self._db, self._transactions = database, transactions

    def read_failed_model_tail(self, *, job_id, vocabulary):
        if type(vocabulary) is not SequentialInspectionVocabulary:
            raise TypeError("sequential inspection vocabulary must be exact.")
        native = SQLiteSequentialInspectionVocabulary(**asdict(vocabulary))
        rows = _SQLiteSequentialInspectionRowsReader(native).read_in_transaction(
            self._db, job_id=job_id, after_sequence=_SIGNED_64_MAX, page_limit=1
        )
        if (
            rows is None
            or rows.tail is None
            or (
                rows.tail.move.move_type != vocabulary.model_move_type
                or rows.tail.move.state is not MoveState.FAILED
            )
        ):
            return None
        return rows


def _require_bounds(*, after_sequence: int, page_limit: int) -> None:
    if (
        type(after_sequence) is not int
        or after_sequence < 0
        or after_sequence > _SIGNED_64_MAX
        or type(page_limit) is not int
        or page_limit < 1
        or page_limit > SQLITE_SEQUENTIAL_INSPECTION_MAX_PAGE_SIZE
    ):
        raise ValueError("sequential inspection bounds are invalid.")


def _runs_for_job(connection: sqlite3.Connection, job_id: str) -> tuple[Run, ...]:
    rows = connection.execute(
        """
        SELECT id, job_id, state, created_at, updated_at
        FROM runs
        WHERE job_id = ?
        ORDER BY created_at, id
        LIMIT 2
        """,
        (job_id,),
    ).fetchall()
    return tuple(run_from_row(row) for row in rows)


def _move_aggregate(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    projected_total: int,
    vocabulary: SQLiteSequentialInspectionVocabulary,
) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT COUNT(*) AS total,
               COUNT(DISTINCT sequence) AS distinct_sequences,
               MIN(sequence) AS minimum_sequence,
               MAX(sequence) AS maximum_sequence,
               COALESCE(SUM(state = 'completed'), 0) AS completed,
               COALESCE(SUM(sequence < ? AND state != 'completed'), 0) AS bad_prefix,
               COALESCE(SUM(sequence = ? AND state NOT IN ('completed','running','failed')), 0)
                   AS bad_tail,
               COALESCE(SUM(move_type = ?), 0) AS memory_moves,
               COALESCE(SUM(move_type = ?), 0) AS model_moves,
               COALESCE(SUM(move_type = ?), 0) AS computer_moves,
               COALESCE(SUM(move_type = ?), 0) AS image_generation_moves,
               COALESCE(SUM(move_type = ?), 0) AS web_search_moves,
               COALESCE(SUM(move_type = ? AND state = 'completed'), 0)
                   AS completed_memory_moves,
               COALESCE(SUM(move_type = ? AND state = 'running'), 0)
                   AS running_memory_moves,
               COALESCE(SUM(move_type = ? AND state = 'completed'), 0)
                   AS completed_computer_moves,
               COALESCE(SUM(move_type = ? AND state = 'running'), 0)
                   AS running_computer_moves,
               COALESCE(SUM(move_type = ? AND state = 'failed'), 0)
                   AS failed_computer_moves,
               COALESCE(SUM(move_type IN (?, ?) AND state = 'completed'), 0)
                   AS completed_native_tool_moves,
               COALESCE(SUM(move_type IN (?, ?) AND state = 'running'), 0)
                   AS running_native_tool_moves,
               COALESCE(SUM(move_type IN (?, ?) AND state = 'failed'), 0)
                   AS failed_native_tool_moves,
               COALESCE(SUM(move_type NOT IN (?, ?, ?, ?, ?)), 0) AS foreign_moves
        FROM moves
        WHERE run_id = ?
        """,
        (
            projected_total,
            projected_total,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.memory_move_type,
            vocabulary.memory_move_type,
            vocabulary.computer_move_type,
            vocabulary.computer_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
            vocabulary.computer_move_type,
            vocabulary.image_generation_move_type,
            vocabulary.web_search_move_type,
            run_id,
        ),
    ).fetchone()
    if row is None:
        raise SQLiteSequentialInspectionReadError("Move aggregate is unavailable.")
    tail = connection.execute(
        "SELECT id, state FROM moves WHERE run_id = ? AND sequence = ? LIMIT 2",
        (run_id, projected_total),
    ).fetchall()
    return {
        **dict(row),
        "tail_id": None if not tail else tail[0]["id"],
        "tail_state": None if not tail else tail[0]["state"],
        "tail_count": len(tail),
    }


def _require_move_aggregate(aggregate: dict[str, Any], *, prefix: Any) -> None:
    total = aggregate["total"]
    if (
        type(total) is not int
        or total != prefix.move_count
        or aggregate["distinct_sequences"] != total
        or aggregate["bad_prefix"] != 0
        or aggregate["bad_tail"] != 0
        or aggregate["foreign_moves"] != 0
        or aggregate["memory_moves"] > 1
        or aggregate["failed_computer_moves"] != 0
    ):
        raise SQLiteSequentialInspectionStructuralError("Move prefix shape is invalid.")
    if total == 0:
        if any(
            value is not None
            for value in (
                aggregate["minimum_sequence"],
                aggregate["maximum_sequence"],
                aggregate["tail_id"],
                aggregate["tail_state"],
                prefix.last_move_id,
                prefix.last_move_state,
            )
        ):
            raise SQLiteSequentialInspectionStructuralError("empty Move prefix has a tail.")
        return
    if (
        aggregate["minimum_sequence"] != 1
        or aggregate["maximum_sequence"] != total
        or aggregate["tail_count"] != 1
        or aggregate["tail_id"] != prefix.last_move_id
        or aggregate["tail_state"] != prefix.last_move_state.value
        or aggregate["completed"] not in {total, total - 1}
    ):
        raise SQLiteSequentialInspectionStructuralError("Move prefix projection is invalid.")


def _page_moves(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    after_sequence: int,
    page_limit: int,
) -> tuple[Move, ...]:
    rows = connection.execute(
        """
        SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
        FROM moves
        WHERE run_id = ? AND sequence > ?
        ORDER BY sequence
        LIMIT ?
        """,
        (run_id, after_sequence, page_limit),
    ).fetchall()
    return tuple(move_from_row(row) for row in rows)


def _events_for_json_identity(
    connection: sqlite3.Connection,
    *,
    event_types: tuple[str, ...],
    json_field: str,
    value: str,
    limit: int,
) -> tuple[Event, ...]:
    if json_field not in {
        "invocation_id",
        "move_id",
        "parent_operation_id",
    }:
        raise ValueError("unsupported event identity field.")
    placeholders = ", ".join("?" for _ in event_types)
    rows = connection.execute(
        f"""
        SELECT {_EVENT_COLUMNS}
        FROM events
        WHERE event_type IN ({placeholders})
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.{json_field}') END = ?
        ORDER BY sequence
        LIMIT ?
        """,
        (*event_types, value, limit),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _memory_recall_events_for_parent(
    connection: sqlite3.Connection,
    *,
    vocabulary: SQLiteSequentialInspectionVocabulary,
    parent_operation_id: str,
    limit: int,
) -> tuple[Event, ...]:
    rows = connection.execute(
        f"""
        SELECT {_EVENT_COLUMNS}
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.parent_operation_id') END = ?
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.capability_name') END = ?
        ORDER BY sequence
        LIMIT ?
        """,
        (
            vocabulary.memory_intent_event_type,
            vocabulary.memory_outcome_event_type,
            parent_operation_id,
            vocabulary.memory_recall_capability_name,
            limit,
        ),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _events_by_ids(
    connection: sqlite3.Connection,
    event_ids: tuple[str, ...],
) -> tuple[Event, ...]:
    if not event_ids:
        return ()
    placeholders = ", ".join("?" for _ in event_ids)
    rows = connection.execute(
        f"SELECT {_EVENT_COLUMNS} FROM events WHERE id IN ({placeholders}) ORDER BY sequence",
        event_ids,
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


def _referenced_observation_memory_events(
    connection: sqlite3.Connection,
    *,
    terminals: tuple[Event, ...],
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
    connection: sqlite3.Connection,
    *,
    outer: tuple[Event, ...],
    sequence: int,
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
    row = connection.execute(
        """
        SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
        FROM moves WHERE id = ? AND sequence < ?
        """,
        (recall_id, sequence),
    ).fetchone()
    return None if row is None else move_from_row(row)


def _prior_computer_move_count(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    sequence: int,
    computer_move_type: str,
) -> int:
    row = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM moves
        WHERE run_id = ? AND sequence < ? AND move_type = ?
        """,
        (run_id, sequence, computer_move_type),
    ).fetchone()
    if row is None or type(row["total"]) is not int or row["total"] < 0:
        raise SQLiteSequentialInspectionReadError("prior computer Move count is unavailable.")
    return row["total"]


def _rollback_no_raise(connection: sqlite3.Connection | None) -> None:
    if connection is None or not connection.in_transaction:
        return
    with suppress(sqlite3.Error):
        connection.execute("ROLLBACK")


def _caused_by_read_failure(exc: BaseException) -> bool:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, (OSError, sqlite3.Error, OverflowError)):
            return True
        cause = cause.__cause__
    return False
