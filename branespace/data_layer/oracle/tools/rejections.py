"""Native bounded canonical rejection receipts; no mutable shadow table."""

from __future__ import annotations

from contextlib import contextmanager

from oracledb import Error

from branespace.data_layer.common.agent_custody.tool_invocations.rejections import (
    append_rejection_event,
    read_rejection_ledger,
    rejection_predecessor,
    rejection_root,
    replay_rejections,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.tools.approvals import OracleToolOperationApprovalStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.approvals import TOOL_APPROVAL_EVENT_TYPE
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.execution.operations import (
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


class OracleToolProposalRejectionStore:
    def __init__(self, connection, *, transactions):
        if type(transactions) is not OracleUnitOfWork or transactions._connection is not connection:
            raise TypeError("tool_rejection_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._events, self._runtime = (
            OracleEventStore(connection, transactions),
            OracleRuntimeStore(connection, transactions),
        )
        self._approvals = OracleToolOperationApprovalStore(connection, transactions=transactions)

    def list_for_run(self, run_id):
        """Read only admitted event metadata, including after refresh or restart."""
        require_correlation_id(run_id)
        with self._read_boundary(), authority_snapshot(self._connection, self._transactions):
            return self._read(run_id)

    def append(self, *, scope, payload, expected_job_id, expected_binding_digest):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        value = validate_tool_proposal_rejection_fact(payload)
        with self._read_boundary():
            run, metadata, prior = rejection_predecessor(
                self, value, expected_job_id, expected_binding_digest
            )
            with repository_write(self, scope), self._transactions.savepoint():
                event = append_rejection_event(self, value, run, metadata, prior)
                return event

    def _read(self, run_id):
        current = read_rejection_ledger(self, run_id, dialect="oracle", readers=_REJECTION_READERS)
        if current is not NotImplemented:
            return current
        _, _, metadata = self._root(run_id)
        rows = native_rows(
            self._connection,
            "SELECT id FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
            "'$.run_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 AND (JSON_VALUE(payload_json, "
            "'$.run_id.stringOnly()' RETURNING VARCHAR2(4000))) = :3 AND JSON_VALUE(payload_json, "
            "'$.run_id.type()') = 'string' ORDER BY sequence FETCH FIRST :4 ROWS ONLY",
            (TOOL_PROPOSAL_REJECTED_EVENT, run_id, run_id, MAX_PROPOSALS + 1),
        )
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
            or (move.move_type != "agent.run.model_inference.v1")
            or (move.payload.get("binding_digest") != metadata["binding_digest"])
            or (move.payload.get("execution_profile") != metadata["execution_profile"])
            or (value["binding_digest"] is not None and value["binding_digest"] not in selected)
        ):
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_invalid")
        invoked = native_row(
            self._connection,
            "SELECT 1 FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
            "'$.source_model_move_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 AND "
            "JSON_VALUE(payload_json, '$.source_model_move_id.type()') = 'string' FETCH FIRST 1 ROWS ONLY",
            (TOOL_INVOCATION_RESERVED_EVENT, move.id),
        )
        if invoked is not None:
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_invoked")
        rows = native_rows(
            self._connection,
            "SELECT DISTINCT (JSON_VALUE(payload_json, '$.approval_id.stringOnly()' RETURNING "
            "VARCHAR2(4000))) AS approval_id FROM events WHERE event_type = :1 AND "
            "(JSON_VALUE(payload_json, '$.source_model_move_id.stringOnly()' RETURNING VARCHAR2(4000))) = "
            ":2 AND JSON_VALUE(payload_json, '$.source_model_move_id.type()') = 'string' FETCH FIRST 2 ROWS"
            " ONLY",
            (TOOL_APPROVAL_EVENT_TYPE, move.id),
        )
        if len(rows) > 1:
            raise ToolProposalRejectionPersistenceError("tool_rejection_approval_invalid")
        for row in rows:
            approval = self._approvals.get_by_id(row["approval_id"])
            if (
                approval is None
                or approval.payload["run_id"] != value["run_id"]
                or approval.payload["source_model_move_id"] != move.id
                or (approval.payload["state"] not in {"denied", "expired", "invalidated"})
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
    OracleToolProposalRejectionStore,
    OracleRuntimeStore,
    OracleEventStore,
)
