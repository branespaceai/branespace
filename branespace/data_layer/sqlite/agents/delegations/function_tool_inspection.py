"""Coherent bounded reads of function-tool Run and retained role history."""

from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass

from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    FunctionToolTurnRows,
    function_tool_turn_by_id,
    function_tool_turn_for_run,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialMoveFactRows,
    _caused_by_read_failure,
    _events_for_json_identity,
    _referenced_observation_memory_events,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import ToolInvocationRecord
from branespace.data_layer.sqlite.agents.delegations.tool_receipts import (
    FunctionToolReceiptRows,
    SQLiteFunctionToolReceiptReader,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore, move_from_row
from branespace.data_layer.sqlite.governance.agent_run_policy.run_captures import (
    read_captured_agent_run_policy,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    Job,
    Move,
    MoveState,
    Run,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE


class FunctionToolRunReadError(RuntimeError):
    """The snapshot could not be read; no raw persistence details are public."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolObservationRows:
    job: Job
    run: Run
    observation_claim_events: tuple[Event, ...]
    observation_terminal_events: tuple[Event, ...]
    observation_memory_events: tuple[Event, ...]


def read_function_tool_observation(*, database_path, job_id, run_id, invocation_id, vocabulary):
    """Read only one Run's bounded Observe lineage, without interpreting it."""
    with (
        closing(connect_readonly_database(database_path)) as connection,
        sqlite_read_snapshot(connection),
    ):
        runtime = SQLiteRuntimeStore(connection)
        job, run = runtime.get_job(job_id), runtime.get_run(run_id)
        if (
            job is None
            or run is None
            or run.job_id != job.id
            or job.payload.get("invocation_id") != invocation_id
        ):
            raise FunctionToolRunReadError("function_tool_observation_unavailable")

        def events(kind):
            return _events_for_json_identity(
                connection,
                event_types=(kind,),
                json_field="invocation_id",
                value=invocation_id,
                limit=2,
            )

        claims = events(vocabulary.observation_claim_event_type)
        terminals = events(vocabulary.observation_terminal_event_type)
        return FunctionToolObservationRows(
            job,
            run,
            claims,
            terminals,
            _referenced_observation_memory_events(connection, terminals=terminals),
        )


class FunctionToolRunStructureError(RuntimeError):
    """Readable canonical metadata contradicts its recorded Run."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolMoveRows:
    move: Move
    runtime_events: tuple[Event, ...]
    role: SQLiteSequentialMoveFactRows | None
    tool: ToolInvocationRecord | None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolRunRows:
    receipts: FunctionToolReceiptRows
    turn: FunctionToolTurnRows | None
    move_count: int
    completed_count: int
    completed_computer_count: int
    running_computer_count: int
    move_state_counts: tuple[tuple[str, MoveState, int], ...]
    page: tuple[FunctionToolMoveRows, ...]
    tail: FunctionToolMoveRows | None
    next_after_sequence: int | None
    job_state_events: tuple[Event, ...]
    run_state_events: tuple[Event, ...]
    success_events: tuple[Event, ...]
    closure_events: tuple[Event, ...]


class SQLiteFunctionToolRunReader:
    def __init__(self, *, database_path, vocabulary):
        self._path, self._vocabulary = database_path, vocabulary
        self._receipts = SQLiteFunctionToolReceiptReader(
            database_path=database_path, vocabulary=vocabulary
        )

    def read(self, *, job_id, after_sequence, page_limit, validate_move):
        try:
            with (
                closing(connect_readonly_database(self._path)) as connection,
                sqlite_read_snapshot(connection),
            ):
                return self._read(
                    connection,
                    job_id=job_id,
                    after_sequence=after_sequence,
                    page_limit=page_limit,
                    validate_move=validate_move,
                )
        except OSError, sqlite3.Error:
            raise FunctionToolRunReadError("function_tool_run_read_unavailable") from None
        except Exception as exc:
            if _caused_by_read_failure(exc):
                raise FunctionToolRunReadError("function_tool_run_read_unavailable") from None
            raise FunctionToolRunStructureError("function_tool_run_structure_invalid") from None

    def read_turn(self, *, session_id, turn_id, validate_move):
        try:
            with (
                closing(connect_readonly_database(self._path)) as connection,
                sqlite_read_snapshot(connection),
            ):
                turn = function_tool_turn_by_id(connection, turn_id=turn_id)
                if turn is None or turn.turn.conversation_id != session_id:
                    return None
                run = None
                if (
                    turn.turn.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
                    and turn.turn.job_id is not None
                ):
                    run = self._read(
                        connection,
                        job_id=turn.turn.job_id,
                        after_sequence=0,
                        page_limit=1,
                        validate_move=validate_move,
                    )
                    if run is None or run.turn != turn:
                        raise ValueError("function_tool_turn_run_missing")
                return turn, run
        except OSError, sqlite3.Error:
            raise FunctionToolRunReadError("function_tool_turn_read_unavailable") from None
        except Exception as exc:
            if _caused_by_read_failure(exc):
                raise FunctionToolRunReadError("function_tool_turn_read_unavailable") from None
            raise FunctionToolRunStructureError("function_tool_turn_structure_invalid") from None

    def read_in_transaction(self, connection, *, job_id, after_sequence, page_limit, validate_move):
        """Read in a caller-owned snapshot; the caller translates failures."""
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise FunctionToolRunReadError("function_tool_inspection_snapshot_required")
        if (
            type(after_sequence) is not int
            or not 0 <= after_sequence <= (1 << 63) - 1
            or type(page_limit) is not int
            or not 1 <= page_limit <= 256
        ):
            raise ValueError("function_tool_inspection_page_invalid")
        return self._read(
            connection,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
            validate_move=validate_move,
        )

    def _read(self, connection, *, job_id, after_sequence, page_limit, validate_move):
        receipts = self._receipts._read(connection, job_id)
        if receipts is None:
            return None
        metadata, run = receipts.job.payload, receipts.run
        maximum_model_rounds = read_captured_agent_run_policy(
            connection, run_id=run.id
        ).policy.maximum_model_rounds
        prefix = SQLiteSequentialRunDelegationStore(connection).get_move_prefix(run.id)
        if prefix is None or prefix.delegation_id != receipts.delegation.delegation_id:
            raise ValueError
        events = SQLiteEventStore(connection)
        tools = {record.move.id: record for record in receipts.invocations}
        page, count, completed, prior, types, states = [], 0, 0, None, Counter(), Counter()
        acquisition_fact_count = 0
        cursor = connection.execute(
            """SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
               FROM moves WHERE run_id = ? ORDER BY sequence""",
            (run.id,),
        )
        while chunk := cursor.fetchmany(256):
            for row in chunk:
                move = move_from_row(row)
                count += 1
                types[move.move_type] += 1
                states[(move.move_type, move.state)] += 1
                if (
                    move.sequence != count
                    or move.state not in {MoveState.RUNNING, MoveState.COMPLETED, MoveState.FAILED}
                    or prior is not None
                    and prior.move.state is not MoveState.COMPLETED
                    or types[self._vocabulary.model_move_type] > maximum_model_rounds
                    or types[self._vocabulary.memory_move_type] > 1
                ):
                    raise ValueError
                runtime = _events(
                    connection,
                    events,
                    types=(MOVE_CREATED_EVENT_TYPE, MOVE_STATE_CHANGED_EVENT_TYPE),
                    field="move_id",
                    identity=move.id,
                    limit=4,
                )
                tool, role = None, None
                if move.move_type == TOOL_INVOCATION_MOVE_TYPE:
                    tool = tools[move.id]
                    if tool.move != move:
                        raise ValueError
                else:
                    role = self._receipts._models._fact_rows(
                        connection,
                        move=move,
                        invocation_id=metadata["invocation_id"],
                        cache={},
                    )
                bundle = FunctionToolMoveRows(move, runtime, role, tool)
                validate_move(bundle, receipts=receipts, prior=prior)
                if move.move_type == COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE:
                    acquisition_fact_count += len(role.events)
                completed += move.state is MoveState.COMPLETED
                if move.sequence > after_sequence and len(page) < page_limit:
                    page.append(bundle)
                prior = bundle
        _require_acquisition_fact_inventory(
            connection,
            invocation_id=metadata["invocation_id"],
            expected_event_count=acquisition_fact_count,
        )
        if (
            prefix.move_count != count
            or prefix.last_move_id != (None if prior is None else prior.move.id)
            or prefix.last_move_state != (None if prior is None else prior.move.state)
            or types[TOOL_INVOCATION_MOVE_TYPE] != len(tools)
        ):
            raise ValueError
        return FunctionToolRunRows(
            receipts=receipts,
            turn=function_tool_turn_for_run(connection, job_id=receipts.job.id, run_id=run.id),
            move_count=count,
            completed_count=completed,
            completed_computer_count=states[
                (self._vocabulary.computer_move_type, MoveState.COMPLETED)
            ],
            running_computer_count=states[(self._vocabulary.computer_move_type, MoveState.RUNNING)],
            move_state_counts=tuple(
                (kind, state, count) for (kind, state), count in states.items()
            ),
            page=tuple(page),
            tail=prior,
            next_after_sequence=page[-1].move.sequence
            if page and page[-1].move.sequence < count
            else None,
            job_state_events=_events(
                connection,
                events,
                types=(JOB_STATE_CHANGED_EVENT_TYPE,),
                field="job_id",
                identity=receipts.job.id,
                limit=3,
            ),
            run_state_events=_events(
                connection,
                events,
                types=(RUN_STATE_CHANGED_EVENT_TYPE,),
                field="run_id",
                identity=run.id,
                limit=3,
            ),
            success_events=_events(
                connection,
                events,
                types=(self._vocabulary.invocation_trace_event_type,),
                field="invocation_id",
                identity=metadata["invocation_id"],
                limit=2,
            ),
            closure_events=_events(
                connection,
                events,
                types=(
                    self._vocabulary.failure_closure_event_type,
                    self._vocabulary.cancellation_closure_event_type,
                ),
                field="invocation_id",
                identity=metadata["invocation_id"],
                limit=2,
            ),
        )


def _require_acquisition_fact_inventory(connection, *, invocation_id, expected_event_count):
    # Per-Move validation already proves every counted fact belongs to this
    # invocation. The scalar query excludes any extra orphan or duplicate fact
    # without retaining an unbounded event list or relying on the visible page.
    actual = connection.execute(
        """SELECT COUNT(*) AS event_count FROM events
           WHERE event_type IN (?, ?)
           AND json_extract(payload_json, '$.invocation_id') = ?""",
        (ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE, invocation_id),
    ).fetchone()["event_count"]
    if actual != expected_event_count:
        raise FunctionToolRunStructureError("function_tool_acquisition_inventory_invalid")


def _events(connection, store, *, types, field, identity, limit):
    # Column paths come only from this module, never a public query parameter.
    if field not in {"job_id", "run_id", "move_id", "invocation_id"}:
        raise ValueError
    rows = connection.execute(
        f"""SELECT id FROM events WHERE event_type IN ({",".join("?" for _ in types)})
            AND json_extract(payload_json, '$.{field}') = ? ORDER BY sequence LIMIT ?""",
        (*types, identity, limit),
    ).fetchall()
    result = tuple(store.get_event(row["id"]) for row in rows)
    if any(event is None for event in result):
        raise ValueError
    return result
