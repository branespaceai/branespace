"""Bounded read-only SQLite evidence for sequential agent Run inspection."""

from __future__ import annotations

import sqlite3
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.events.store import event_from_row
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import (
    SQLiteRuntimeStore,
    move_from_row,
    run_from_row,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, MoveState, Run
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event

SQLITE_SEQUENTIAL_INSPECTION_MAX_PAGE_SIZE = 256
_SIGNED_64_MAX = (1 << 63) - 1
_EVENT_COLUMNS = "sequence, id, event_type, actor_id, source, payload_json, created_at"


class SQLiteSequentialInspectionReadError(RuntimeError):
    """The coherent read could not be completed."""


class SQLiteSequentialInspectionStructuralError(RuntimeError):
    """Readable durable rows contradict the sequential lifecycle grammar."""


@dataclass(frozen=True, slots=True)
class SQLiteSequentialInspectionVocabulary:
    memory_move_type: str
    memory_recall_capability_name: str
    model_move_type: str
    memory_intent_event_type: str
    memory_outcome_event_type: str
    model_selection_event_type: str
    model_intent_event_type: str
    model_started_event_type: str
    model_terminal_event_types: tuple[str, ...]
    invocation_trace_event_type: str
    memory_relation_type: str
    model_relation_type: str
    failure_closure_event_type: str
    cancellation_closure_event_type: str
    observation_claim_event_type: str
    observation_terminal_event_type: str

    def __post_init__(self) -> None:
        values = (
            self.memory_move_type,
            self.memory_recall_capability_name,
            self.model_move_type,
            self.memory_intent_event_type,
            self.memory_outcome_event_type,
            self.model_selection_event_type,
            self.model_intent_event_type,
            self.model_started_event_type,
            *self.model_terminal_event_types,
            self.invocation_trace_event_type,
            self.memory_relation_type,
            self.model_relation_type,
            self.failure_closure_event_type,
            self.cancellation_closure_event_type,
            self.observation_claim_event_type,
            self.observation_terminal_event_type,
        )
        if not self.model_terminal_event_types or any(
            type(value) is not str or not value or value != value.strip() for value in values
        ):
            raise ValueError("sequential inspection vocabulary is invalid.")


@dataclass(frozen=True, slots=True)
class SQLiteSequentialMoveFactRows:
    move: Move
    events: tuple[Event, ...]
    relations: tuple[Relation, ...]
    prior_recall_move: Move | None


@dataclass(frozen=True, slots=True)
class SQLiteSequentialInspectionRows:
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    observed_total: int
    completed_prefix_count: int
    page: tuple[SQLiteSequentialMoveFactRows, ...]
    tail: SQLiteSequentialMoveFactRows | None
    next_after_sequence: int | None
    success_events: tuple[Event, ...]
    closure_events: tuple[Event, ...]
    observation_claim_events: tuple[Event, ...]
    observation_terminal_events: tuple[Event, ...]
    observation_memory_events: tuple[Event, ...]
    outer_shape_valid: bool
    resource_quarantined: bool


class SQLiteSequentialInspectionReader:
    """Open an existing database afresh and return one coherent bounded read."""

    __slots__ = ("_database_path", "_vocabulary")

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
    ) -> SQLiteSequentialInspectionRows | None:
        _require_bounds(after_sequence=after_sequence, page_limit=page_limit)
        connection: sqlite3.Connection | None = None
        try:
            connection = connect_readonly_database(self._database_path)
            connection.execute("BEGIN")
            rows = self._read_in_transaction(
                connection,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
            connection.execute("ROLLBACK")
            return rows
        except SQLiteSequentialInspectionStructuralError:
            _rollback_no_raise(connection)
            raise
        except SQLiteSequentialInspectionReadError:
            _rollback_no_raise(connection)
            raise
        except (TypeError, ValueError) as exc:
            _rollback_no_raise(connection)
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

    def _read_in_transaction(
        self,
        connection: sqlite3.Connection,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SQLiteSequentialInspectionRows | None:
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
        quarantined = _resource_is_quarantined(connection, physical_lock_id=lock_id)
        return SQLiteSequentialInspectionRows(
            job=job,
            run=run,
            delegation=delegation,
            observed_total=total,
            completed_prefix_count=aggregate["completed"],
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
        )
        cache[move.id] = result
        return result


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
               COALESCE(SUM(move_type = ? AND state = 'completed'), 0)
                   AS completed_memory_moves,
               COALESCE(SUM(move_type = ? AND state = 'running'), 0)
                   AS running_memory_moves,
               COALESCE(SUM(move_type NOT IN (?, ?)), 0) AS foreign_moves
        FROM moves
        WHERE run_id = ?
        """,
        (
            projected_total,
            projected_total,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
            vocabulary.memory_move_type,
            vocabulary.memory_move_type,
            vocabulary.memory_move_type,
            vocabulary.model_move_type,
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


def _outer_shape_is_valid(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    invocation_id: str,
    aggregate: dict[str, Any],
    vocabulary: SQLiteSequentialInspectionVocabulary,
) -> bool:
    model = connection.execute(
        """
        SELECT COALESCE(SUM(event_type = ?), 0) AS selections,
               COALESCE(SUM(event_type = ?), 0) AS intents,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS selection_moves,
               COUNT(DISTINCT CASE WHEN event_type = ? AND json_valid(payload_json)
                    THEN json_extract(payload_json, '$.move_id') END) AS intent_moves,
               COALESCE(SUM(NOT EXISTS (
                    SELECT 1 FROM moves
                    WHERE moves.id = CASE WHEN json_valid(events.payload_json)
                        THEN json_extract(events.payload_json, '$.move_id') END
                      AND moves.run_id = ? AND moves.move_type = ?
               )), 0) AS foreign_rows
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.invocation_id') END = ?
        """,
        (
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            run_id,
            vocabulary.model_move_type,
            vocabulary.model_selection_event_type,
            vocabulary.model_intent_event_type,
            invocation_id,
        ),
    ).fetchone()
    memory = connection.execute(
        """
        SELECT COALESCE(SUM(event_type = ?), 0) AS intents,
               COALESCE(SUM(event_type = ?), 0) AS outcomes,
               COUNT(DISTINCT CASE WHEN json_valid(payload_json)
                    THEN json_extract(payload_json, '$.operation_id') END) AS operations
        FROM events
        WHERE event_type IN (?, ?)
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.parent_operation_id') END = ?
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.capability_name') END = ?
        """,
        (
            vocabulary.memory_intent_event_type,
            vocabulary.memory_outcome_event_type,
            vocabulary.memory_intent_event_type,
            vocabulary.memory_outcome_event_type,
            invocation_id,
            vocabulary.memory_recall_capability_name,
        ),
    ).fetchone()
    relation = connection.execute(
        """
        SELECT COUNT(DISTINCT relations.id) AS relation_count,
               COALESCE(SUM(moves.state != 'completed'), 0) AS noncompleted,
               COALESCE(SUM(
                    (relations.relation_type = ? AND moves.move_type != ?)
                    OR (relations.relation_type = ? AND moves.move_type != ?)
               ), 0) AS wrong_role
        FROM relations
        JOIN relation_participants AS anchors ON anchors.relation_id = relations.id
        JOIN moves ON anchors.target_type = 'move' AND anchors.target_id = moves.id
        WHERE moves.run_id = ? AND relations.relation_type IN (?, ?)
        """,
        (
            vocabulary.memory_relation_type,
            vocabulary.memory_move_type,
            vocabulary.model_relation_type,
            vocabulary.model_move_type,
            run_id,
            vocabulary.memory_relation_type,
            vocabulary.model_relation_type,
        ),
    ).fetchone()
    model_count = aggregate["model_moves"]
    memory_count = aggregate["memory_moves"]
    completed_count = aggregate["completed"]
    memory_outcomes = memory["outcomes"]
    memory_outcome_valid = (
        memory_outcomes == aggregate["completed_memory_moves"]
        if aggregate["completed_memory_moves"] or aggregate["running_memory_moves"]
        else memory_outcomes <= memory_count
    )
    return bool(
        model["selections"] == model_count
        and model["intents"] == model_count
        and model["selection_moves"] == model_count
        and model["intent_moves"] == model_count
        and model["foreign_rows"] == 0
        and memory["intents"] == memory_count
        and memory["operations"] == memory_count
        and memory_outcome_valid
        and relation["relation_count"] == completed_count
        and relation["noncompleted"] == 0
        and relation["wrong_role"] == 0
    )


def _resource_is_quarantined(
    connection: sqlite3.Connection,
    *,
    physical_lock_id: str,
) -> bool:
    row = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM computer_execution_operations
        WHERE physical_resource_lock_id = ? AND state = 'intent_recorded'
        """,
        (physical_lock_id,),
    ).fetchone()
    if row is None or type(row["total"]) is not int or row["total"] > 1:
        raise SQLiteSequentialInspectionStructuralError(
            "computer resource quarantine projection is ambiguous."
        )
    return row["total"] == 1


def _rollback_no_raise(connection: sqlite3.Connection | None) -> None:
    if connection is None or not connection.in_transaction:
        return
    with suppress(sqlite3.Error):
        connection.execute("ROLLBACK")
