"""Bounded read-only joins for canonical function-tool receipt projections."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass

from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
    SQLiteSequentialMoveFactRows,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
    ToolInvocationRecord,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_proposal_rejections import (
    SQLiteToolProposalRejectionStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore, run_from_row
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    Job,
    Run,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    MAX_TOOL_CALLS,
    require_correlation_id,
)


class FunctionToolReceiptReadError(RuntimeError):
    """No provider data or raw persistence exception crosses this read boundary."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolReceiptRows:
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    root_events: tuple[Event, ...]
    invocations: tuple[ToolInvocationRecord, ...]
    approvals: tuple[ToolOperationApproval, ...]
    rejections: tuple[Event, ...]
    source_models: tuple[SQLiteSequentialMoveFactRows, ...]
    invocation_events: tuple[Event, ...]


class SQLiteFunctionToolReceiptReader:
    def __init__(self, *, database_path, vocabulary):
        self._database_path = database_path
        self._models = SQLiteSequentialInspectionReader(database_path, vocabulary=vocabulary)

    def read(self, job_id):
        require_correlation_id(job_id)
        try:
            with (
                closing(connect_readonly_database(self._database_path)) as connection,
                sqlite_read_snapshot(connection),
            ):
                return self._read(connection, job_id)
        except Exception:
            raise FunctionToolReceiptReadError("function_tool_receipt_read_unavailable") from None

    def _read(self, connection, job_id):
        runtime, events = SQLiteRuntimeStore(connection), SQLiteEventStore(connection)
        job = runtime.get_job(job_id)
        if job is None:
            return None
        if job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
            raise ValueError
        metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
        if metadata["execution_profile"] not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            raise ValueError
        rows = connection.execute(
            "SELECT id, job_id, state, created_at, updated_at FROM runs WHERE job_id = ? LIMIT 2",
            (job.id,),
        ).fetchall()
        if len(rows) != 1:
            raise ValueError
        run = run_from_row(rows[0])
        root_rows = connection.execute(
            """SELECT id FROM events WHERE
               (event_type = ? AND json_extract(payload_json, '$.job_id') = ?) OR
               (event_type = ? AND json_extract(payload_json, '$.run_id') = ?)
               ORDER BY sequence LIMIT 3""",
            (JOB_CREATED_EVENT_TYPE, job.id, RUN_CREATED_EVENT_TYPE, run.id),
        ).fetchall()
        if len(root_rows) != 2:
            raise ValueError
        root_events = tuple(events.get_event(row["id"]) for row in root_rows)
        delegation = SQLiteSequentialRunDelegationStore(connection).get(metadata["delegation_id"])
        if (
            delegation is None
            or delegation.scope.run_id != run.id
            or delegation.scope.job_id != job.id
        ):
            raise ValueError
        # Stores receive the same UoW identity for their canonical lineage readers.
        # No mutation is invoked, and the underlying connection is SQLite mode=ro.
        transactions = SQLiteUnitOfWork(connection)
        invocations = SQLiteToolInvocationStore(connection, transactions=transactions).list_for_run(
            run.id
        )
        approvals = SQLiteToolOperationApprovalStore(
            connection, transactions=transactions
        ).list_for_run(run.id)
        rejections = SQLiteToolProposalRejectionStore(
            connection, transactions=transactions
        ).list_for_run(run.id)
        tool_moves = connection.execute(
            "SELECT id FROM moves WHERE run_id = ? AND move_type = ? ORDER BY sequence LIMIT ?",
            (run.id, TOOL_INVOCATION_MOVE_TYPE, MAX_TOOL_CALLS + 1),
        ).fetchall()
        if tuple(row["id"] for row in tool_moves) != tuple(
            record.move.id for record in invocations
        ):
            raise ValueError
        source_ids = tuple(
            dict.fromkeys(
                [item.payload["source_model_move_id"] for item in approvals]
                + [event.payload["source_model_move_id"] for event in rejections]
            )
        )
        if len(source_ids) > MAX_PROPOSALS:
            raise ValueError
        sources = []
        for move_id in source_ids:
            move = runtime.get_move(move_id)
            if (
                move is None
                or move.run_id != run.id
                or move.move_type != self._models._vocabulary.model_move_type
            ):
                raise ValueError
            sources.append(
                self._models._fact_rows(
                    connection, move=move, invocation_id=metadata["invocation_id"], cache={}
                )
            )
        invocation_events = tuple(
            events.get_event(event_id)
            for record in invocations
            for event_id in (
                record.reservation_event_id,
                record.dispatch_event_id,
                record.settlement_event_id,
            )
            if event_id is not None
        )
        if any(event is None for event in invocation_events):
            raise ValueError
        return FunctionToolReceiptRows(
            job,
            run,
            delegation,
            root_events,
            invocations,
            approvals,
            rejections,
            tuple(sources),
            invocation_events,
        )
