"""Native bounded canonical rejection receipts; no mutable shadow table."""

from __future__ import annotations

from contextlib import contextmanager

from pyodbc import Error

from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.extensions.runtime import SQLServerRuntimeStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.tools.approvals import SQLServerToolOperationApprovalStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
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


class SQLServerToolProposalRejectionStore:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not SQLServerUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("tool_rejection_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._events, self._runtime = (
            SQLServerEventStore(connection, transactions),
            SQLServerRuntimeStore(connection, transactions),
        )
        self._approvals = SQLServerToolOperationApprovalStore(connection, transactions=transactions)

    def list_for_run(self, run_id):
        """Read only admitted event metadata, including after refresh or restart."""
        require_correlation_id(run_id)
        with self._read_boundary(), authority_snapshot(self._connection, self._transactions):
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
                or (run.state is not RunState.RUNNING)
                or (not moves)
                or (moves[-1].id != value["source_model_move_id"])
                or any(move.state is not MoveState.COMPLETED for move in moves)
                or any((move.sequence != ordinal for ordinal, move in enumerate(moves, 1)))
                or any(
                    event.payload["source_model_move_id"] == value["source_model_move_id"]
                    for event in prior
                )
                or (prior and prior[-1].payload["proposal_ordinal"] >= value["proposal_ordinal"])
                or (len(prior) >= MAX_PROPOSALS)
            ):
                raise ToolProposalRejectionPersistenceError("tool_rejection_parent_invalid")
            self._require_source(value, metadata)
            with repository_write(self, scope), self._transactions.savepoint():
                event = self._events.append(
                    event_type=TOOL_PROPOSAL_REJECTED_EVENT,
                    actor_id=metadata["agent_provider_plugin_id"],
                    source=TOOL_INVOCATION_EVENT_SOURCE,
                    payload=value,
                )
                if self._read(run.id) != prior + (event,):
                    raise ToolProposalRejectionPersistenceError("tool_rejection_readback_invalid")
                return event

    def _read(self, run_id):
        _, _, metadata = self._root(run_id)
        rows = native_rows(
            self._connection,
            (
                "SELECT id FROM events WHERE event_type = %(1)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'run_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'run_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END) = %(2)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'run_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'run_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END) = %(3)s AND (CASE "
                "[__core__].core_json_type(payload_json,N'$',N'run_id') WHEN 0 THEN 'null' "
                "WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
                "'array' WHEN 5 THEN 'object' END) = 'string' ORDER BY sequence OFFSET 0 ROWS "
                "FETCH NEXT %(4)s ROWS ONLY"
            ),
            (TOOL_PROPOSAL_REJECTED_EVENT, run_id, run_id, MAX_PROPOSALS + 1),
        )
        if len(rows) > MAX_PROPOSALS:
            raise ToolProposalRejectionPersistenceError("tool_rejection_limit_invalid")
        result, sources, ordinal, source_sequence = ([], set(), 0, 0)
        for row in rows:
            event = self._events.get_event(row["id"])
            if event is None:
                raise ToolProposalRejectionPersistenceError("tool_rejection_event_missing")
            value = validate_tool_proposal_rejection_fact(event.payload)
            if (
                event.event_type != TOOL_PROPOSAL_REJECTED_EVENT
                or event.source != TOOL_INVOCATION_EVENT_SOURCE
                or event.actor_id != metadata["agent_provider_plugin_id"]
                or (value["run_id"] != run_id)
                or (value["proposal_ordinal"] <= ordinal)
                or (value["source_model_move_id"] in sources)
            ):
                raise ToolProposalRejectionPersistenceError("tool_rejection_lineage_invalid")
            sequence = self._require_source(value, metadata)
            if sequence <= source_sequence:
                raise ToolProposalRejectionPersistenceError("tool_rejection_source_order_invalid")
            sources.add(value["source_model_move_id"])
            ordinal = value["proposal_ordinal"]
            source_sequence = sequence
            result.append(event)
        return tuple(result)

    def _root(self, run_id):
        run = self._runtime.get_run(run_id)
        job = None if run is None else self._runtime.get_job(run.job_id)
        if run is None or job is None or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
            raise ToolProposalRejectionPersistenceError("tool_rejection_root_invalid")
        metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
        if metadata["execution_profile"] not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            raise ToolProposalRejectionPersistenceError("tool_rejection_profile_invalid")
        return (job, run, metadata)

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
            (
                "SELECT TOP (1) 1 FROM events WHERE event_type = %(1)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'source_model_move_id',N"
                "'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'source_model_move_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8) END) = %(2)s AND (CASE "
                "[__core__].core_json_type(payload_json,N'$',N'source_model_move_id') WHEN 0 "
                "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                "WHEN 4 THEN 'array' WHEN 5 THEN 'object' END) = 'string' "
            ),
            (TOOL_INVOCATION_RESERVED_EVENT, move.id),
        )
        if invoked is not None:
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_invoked")
        rows = native_rows(
            self._connection,
            (
                "SELECT DISTINCT TOP (2) (CASE WHEN (LEN((([__core__].core_json_scalar(payload_"
                "json,N'$',N'approval_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)"
                "<=4000 THEN ([__core__].core_json_scalar(payload_json,N'$',N'approval_id',N'1'"
                ") COLLATE Latin1_General_100_BIN2_UTF8) END) AS approval_id FROM events WHERE "
                "event_type = %(1)s AND (CASE WHEN (LEN((([__core__].core_json_scalar(payload_j"
                "son,N'$',N'source_model_move_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'source_model_move_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8) END) = %(2)s AND (CASE "
                "[__core__].core_json_type(payload_json,N'$',N'source_model_move_id') WHEN 0 "
                "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                "WHEN 4 THEN 'array' WHEN 5 THEN 'object' END) = 'string' "
            ),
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
