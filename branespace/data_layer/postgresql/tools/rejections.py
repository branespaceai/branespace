"""Native bounded canonical rejection receipts; no mutable shadow table."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

from psycopg import Error
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.agent_custody.tool_invocations.rejections import (
    read_rejection_ledger,
    rejection_root,
    replay_rejections,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.extensions.runtime import PostgreSQLRuntimeStore
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.tools.approvals import PostgreSQLToolOperationApprovalStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.authority.approvals import TOOL_APPROVAL_EVENT_TYPE
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
    validate_tool_proposal_rejection_fact,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    require_correlation_id,
)
from branespace.kernel.ports.tools.rejections import (
    ToolProposalRejectionPersistenceError as ToolProposalRejectionPersistenceError,
)


class PostgreSQLToolProposalRejectionStore:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("tool_rejection_transaction_invalid")
        self._connection, self._transactions = connection, transactions
        self._events, self._runtime = (
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLRuntimeStore(connection, transactions),
        )
        self._approvals = PostgreSQLToolOperationApprovalStore(
            connection, transactions=transactions
        )

    def list_for_run(self, run_id):
        """Read only admitted event metadata, including after refresh or restart."""
        require_correlation_id(run_id)
        with (
            self._read_boundary(),
            (
                nullcontext()
                if self._connection.info.transaction_status != TransactionStatus.IDLE
                else postgresql_read_snapshot(self._connection)
            ),
        ):
            return self._read(run_id)

    def append(self, *, scope, payload, expected_job_id, expected_binding_digest):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        value = validate_tool_proposal_rejection_fact(payload)
        with self._read_boundary():
            job, run, metadata = self._root(value["run_id"])
            metadata = validate_sequential_agent_run_job_metadata(job.payload)
            prior = self._read(run.id)
            moves = self._runtime.list_moves_for_run(run.id)
            if (
                job.id != expected_job_id
                or metadata["binding_digest"] != expected_binding_digest
                or job.state is not JobState.RUNNING
                or run.state is not RunState.RUNNING
                or not moves
                or moves[-1].id != value["source_model_move_id"]
                or any(move.state is not MoveState.COMPLETED for move in moves)
                or any(move.sequence != ordinal for ordinal, move in enumerate(moves, 1))
                or any(
                    event.payload["source_model_move_id"] == value["source_model_move_id"]
                    for event in prior
                )
                or (prior and prior[-1].payload["proposal_ordinal"] >= value["proposal_ordinal"])
                or len(prior) >= MAX_PROPOSALS
            ):
                raise ToolProposalRejectionPersistenceError("tool_rejection_parent_invalid")
            self._require_source(value, metadata)
            with repository_write(self, scope):
                self._connection.execute("SAVEPOINT tool_proposal_rejection")
                try:
                    event = self._events.append(
                        event_type=TOOL_PROPOSAL_REJECTED_EVENT,
                        actor_id=metadata["agent_provider_plugin_id"],
                        source=TOOL_INVOCATION_EVENT_SOURCE,
                        payload=value,
                    )
                    if self._read(run.id) != prior + (event,):
                        raise ToolProposalRejectionPersistenceError(
                            "tool_rejection_readback_invalid"
                        )
                    self._connection.execute("RELEASE SAVEPOINT tool_proposal_rejection")
                    return event
                except BaseException:
                    self._connection.execute("ROLLBACK TO SAVEPOINT tool_proposal_rejection")
                    self._connection.execute("RELEASE SAVEPOINT tool_proposal_rejection")
                    raise

    def _read(self, run_id):
        current = read_rejection_ledger(
            self, run_id, dialect="postgresql", readers=_REJECTION_READERS
        )
        if current is not NotImplemented:
            return current
        _, _, metadata = self._root(run_id)
        rows = self._connection.execute(
            """SELECT id FROM events WHERE event_type = %s
               AND (payload_json::jsonb ->> 'run_id') = %s
               AND (payload_json::jsonb ->> 'run_id') COLLATE "C" = %s
               AND jsonb_typeof(payload_json::jsonb -> 'run_id') = 'string'
               ORDER BY sequence LIMIT %s""",
            (TOOL_PROPOSAL_REJECTED_EVENT, run_id, run_id, MAX_PROPOSALS + 1),
        ).fetchall()
        if len(rows) > MAX_PROPOSALS:
            raise ToolProposalRejectionPersistenceError("tool_rejection_limit_invalid")
        return replay_rejections(
            self, run_id, metadata, (self._events.get_event(row["id"]) for row in rows)
        )

    def _root(self, run_id):
        run = self._runtime.get_run(run_id)
        job = None if run is None else self._runtime.get_job(run.job_id)
        return rejection_root(job, run)

    def _require_source(self, value, metadata):
        move = self._runtime.get_move(value["source_model_move_id"])
        selected = {
            SavedToolBinding(item).digest for item in metadata["binding"]["function_tool_bindings"]
        }
        if (
            move is None
            or move.run_id != value["run_id"]
            or move.state is not MoveState.COMPLETED
            or move.move_type != "agent.run.model_inference.v1"
            or move.payload.get("binding_digest") != metadata["binding_digest"]
            or move.payload.get("execution_profile") != metadata["execution_profile"]
            or (value["binding_digest"] is not None and value["binding_digest"] not in selected)
        ):
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_invalid")
        invoked = self._connection.execute(
            """SELECT 1 FROM events WHERE event_type = %s
               AND (payload_json::jsonb ->> 'source_model_move_id') COLLATE "C" = %s
               AND jsonb_typeof(payload_json::jsonb -> 'source_model_move_id') = 'string' LIMIT 1""",
            (TOOL_INVOCATION_RESERVED_EVENT, move.id),
        ).fetchone()
        if invoked is not None:
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_invoked")
        rows = self._connection.execute(
            """SELECT DISTINCT (payload_json::jsonb ->> 'approval_id') COLLATE "C" AS approval_id
               FROM events WHERE event_type = %s
               AND (payload_json::jsonb ->> 'source_model_move_id') COLLATE "C" = %s
               AND jsonb_typeof(payload_json::jsonb -> 'source_model_move_id') = 'string' LIMIT 2""",
            (TOOL_APPROVAL_EVENT_TYPE, move.id),
        ).fetchall()
        if len(rows) > 1:
            raise ToolProposalRejectionPersistenceError("tool_rejection_approval_invalid")
        for row in rows:
            approval = self._approvals.get_by_id(row["approval_id"])
            if (
                approval is None
                or approval.payload["run_id"] != value["run_id"]
                or approval.payload["source_model_move_id"] != move.id
                or approval.payload["state"] not in {"denied", "expired", "invalidated"}
            ):
                raise ToolProposalRejectionPersistenceError("tool_rejection_approval_not_terminal")
        return move.sequence

    @contextmanager
    def _read_boundary(self):
        try:
            if any(
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
                for participant in (self._events, self._runtime, self._approvals)
            ):
                raise ToolProposalRejectionPersistenceError("tool_rejection_participants_changed")
            yield
        except Error, ValueError, KeyError, TypeError:
            raise ToolProposalRejectionPersistenceError(
                "tool_rejection_persistence_unavailable"
            ) from None


_REJECTION_READERS = graph_reader_implementations(
    PostgreSQLToolProposalRejectionStore,
    PostgreSQLRuntimeStore,
    PostgreSQLEventStore,
)
