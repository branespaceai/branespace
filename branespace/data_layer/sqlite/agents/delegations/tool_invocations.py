"""Agent-tool invocation ledger with atomic approval/budget and strict readback."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from typing import Any

from branespace.data_layer.common.agent_custody.tool_invocations.pending_history import (
    capture_history_readers,
    pending_history_inputs,
    read_budget_parents,
)
from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
    read_invocation_dependencies,
    read_invocation_rows,
)
from branespace.data_layer.common.agent_custody.tool_invocations.readback_set import (
    final_invocation_record,
    read_invocation_history,
    read_invocations,
    require_unused_reservation,
    transition_prefix,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    SQLiteRememberedToolApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_delegations import (
    SQLiteToolDelegationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_MOVE_TYPE,
    TOOL_INVOCATION_RELATION_TYPE,
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
    RunToolLimits,
    ToolInvocationReservation,
    tool_invocation_dispatch_fact,
    tool_invocation_move_metadata,
    tool_invocation_settlement_fact,
    validate_tool_invocation_dispatch_fact,
    validate_tool_invocation_settlement_fact,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
    MAX_TOOL_CALLS,
    require_correlation_id,
    require_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationPersistenceError as ToolInvocationPersistenceError,
)
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationRecord as ToolInvocationRecord,
)

_EVENTS = (
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
)


class SQLiteToolInvocationStore:
    """No dispatch or resumption. Runtime changes share the caller's exact UoW."""

    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection, transactions=transactions)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)
        self._runtime = SQLiteRuntimeStore(connection)
        self._approvals = SQLiteToolOperationApprovalStore(connection, transactions=transactions)

    def apply_command(self, command, *, scope):
        from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
            apply_invocation_command,
        )

        return apply_invocation_command(
            self, command, scope=scope, dialect="sqlite", implementations=_READBACK_READERS
        )

    def get(self, invocation_id: str) -> ToolInvocationRecord | None:
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            require_correlation_id(invocation_id)
            # The shared receipt reader acquires the complete current rows in
            # this snapshot. Do not route it through SELECT-by-SELECT replay.
            return self._read(invocation_id)

    def get_many(self, invocation_ids: tuple[str, ...]) -> tuple[ToolInvocationRecord | None, ...]:
        """Read one bounded complete receipt set inside the original snapshot."""
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            return read_invocations(
                self,
                invocation_ids,
                dialect="sqlite",
                implementations=_READBACK_READERS,
                fallback=self.get,
            )

    def list_remote_dispatches(
        self, *, after_invocation_id: str = "", limit: int = 100
    ) -> tuple[ToolInvocationRecord, ...]:
        """Page retained remote dispatches for startup observation, never execution.

        Include settled candidates so their canonical settlement is validated
        before a startup observer decides that they need no failure observation.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")
        if after_invocation_id:
            require_correlation_id(after_invocation_id)
        elif type(after_invocation_id) is not str:
            raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            # Keep the full lineage predicate beside the exact dispatch type:
            # it admits the existing partial lineage index for the joined probe.
            rows = self._connection.execute(
                """SELECT json_extract(r.payload_json, '$.invocation_id') AS invocation_id
                   FROM events r
                   WHERE r.source = 'kernel.agent_tools'
                     AND r.event_type = 'kernel.agent_tool.invocation.reserved'
                     AND json_extract(r.payload_json, '$.record.approved_record.source_class')
                         = 'remote_mcp'
                     AND json_extract(r.payload_json, '$.invocation_id') > ?
                     AND EXISTS (
                         SELECT 1 FROM events d
                         WHERE d.source = 'kernel.agent_tools'
                           AND d.event_type IN (
                               'kernel.agent_tool.invocation.reserved',
                               'kernel.agent_tool.invocation.dispatch_started',
                               'kernel.agent_tool.invocation.settled')
                           AND d.event_type = 'kernel.agent_tool.invocation.dispatch_started'
                           AND json_extract(d.payload_json, '$.invocation_id')
                               = json_extract(r.payload_json, '$.invocation_id'))
                   ORDER BY json_extract(r.payload_json, '$.invocation_id') LIMIT ?""",
                (after_invocation_id, limit),
            ).fetchall()
            records = read_invocation_history(
                self, rows, dialect="sqlite", implementations=_READBACK_READERS
            )
            if any(
                record is None
                or record.dispatch is None
                or record.reservation.approval.payload["source_class"] != "remote_mcp"
                for record in records
            ):
                raise ToolInvocationPersistenceError("tool_dispatch_page_invalid")
            return records

    def list_for_run(self, run_id: str) -> tuple[ToolInvocationRecord, ...]:
        """Read bounded canonical lineages, including orphan or foreign-source facts."""
        require_correlation_id(run_id)
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            rows = self._connection.execute(
                """SELECT id, source, json_extract(payload_json, '$.invocation_id') AS invocation_id
                   FROM events WHERE event_type IN (?, ?, ?)
                   AND json_extract(payload_json, '$.run_id') = ? ORDER BY sequence LIMIT ?""",
                (*_EVENTS, run_id, MAX_TOOL_CALLS * 3 + 1),
            ).fetchall()
            ids = tuple(dict.fromkeys(row["invocation_id"] for row in rows))
            if (
                len(rows) > MAX_TOOL_CALLS * 3
                or len(ids) > MAX_TOOL_CALLS
                or any(row["source"] != TOOL_INVOCATION_EVENT_SOURCE for row in rows)
            ):
                raise ToolInvocationPersistenceError("tool_run_history_invalid")
            records = read_invocations(
                self, ids, dialect="sqlite", implementations=_READBACK_READERS, fallback=self._read
            )
            if any(
                record is None or record.reservation.approval.payload["run_id"] != run_id
                for record in records
            ):
                raise ToolInvocationPersistenceError("tool_run_history_invalid")
            expected = {
                event_id
                for record in records
                for event_id in (
                    record.reservation_event_id,
                    record.dispatch_event_id,
                    record.settlement_event_id,
                )
                if event_id is not None
            }
            if {row["id"] for row in rows} != expected:
                raise ToolInvocationPersistenceError("tool_run_history_invalid")
            return records

    def _lineage_sql(self):
        return """SELECT id, event_type, payload_json FROM events WHERE source = 'kernel.agent_tools'
            AND event_type IN (
            'kernel.agent_tool.invocation.reserved',
            'kernel.agent_tool.invocation.dispatch_started',
            'kernel.agent_tool.invocation.settled'
            ) AND json_extract(payload_json, '$.invocation_id') = ?
            ORDER BY sequence LIMIT 4"""

    def _read(
        self, invocation_id: str, *, check_move_state: bool = True, _acquired=None
    ) -> ToolInvocationRecord | None:
        require_correlation_id(invocation_id)
        # Fixed predicates let SQLite prove the existing partial lineage index applies.
        lineage_sql = self._lineage_sql()
        acquired = (
            _acquired
            if _acquired is not None
            else read_invocation_rows(
                self,
                invocation_id,
                dialect="sqlite",
                implementations=_READBACK_READERS,
                lineage_sql=lineage_sql,
            )
        )
        if acquired is None:
            rows = self._connection.execute(
                lineage_sql,
                (invocation_id,),
            ).fetchall()
        else:
            rows = acquired["invocation"]
        if not rows:
            return None
        if len(rows) > 3 or rows[0]["event_type"] != TOOL_INVOCATION_RESERVED_EVENT:
            raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
        reservation = ToolInvocationReservation.from_reserved_fact(
            parse_bounded_json(rows[0]["payload_json"], maximum_bytes=49_152)
        )
        if reservation.payload["invocation_id"] != invocation_id:
            raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
        dispatch = settlement = None
        dispatch_id = settlement_id = None
        for row in rows[1:]:
            fact = parse_bounded_json(row["payload_json"], maximum_bytes=16_384)
            if (
                row["event_type"] == TOOL_INVOCATION_DISPATCH_EVENT
                and dispatch is None
                and settlement is None
            ):
                validate_tool_invocation_dispatch_fact(reservation, fact)
                dispatch = fact
                dispatch_id = row["id"]
            elif row["event_type"] == TOOL_INVOCATION_SETTLED_EVENT and settlement is None:
                validate_tool_invocation_settlement_fact(
                    reservation, fact, dispatched=dispatch is not None
                )
                if dispatch is not None and fact["settled_at"] < dispatch["dispatched_at"]:
                    raise ToolInvocationPersistenceError("tool_settlement_time_invalid")
                settlement = fact
                settlement_id = row["id"]
            else:
                raise ToolInvocationPersistenceError("tool_invocation_lineage_invalid")
        dependencies = read_invocation_dependencies(
            self,
            reservation,
            dialect="sqlite",
            implementations=_READBACK_READERS,
            groups=acquired,
        )
        if dependencies is None:
            brane = self._branes.get_brane(invocation_id)
            relation = self._relations.get_relation(invocation_id)
        else:
            brane, relation, consumed_approval, move = dependencies
        if (
            brane is None
            or brane.brane_type != TOOL_INVOCATION_RESERVATION_SCHEMA_ID
            or brane.source_event_id != rows[0]["id"]
            or relation is None
            or relation.relation_type != TOOL_INVOCATION_RELATION_TYPE
            or relation.source_event_id != rows[0]["id"]
            or relation.participants != _participants(reservation, rows[0]["id"])
        ):
            raise ToolInvocationPersistenceError("tool_invocation_causality_missing")
        approval = reservation.approval
        consumed = approval.transition(
            "consumed", expected_revision=2, now=reservation.payload["issued_at"]
        )
        if dependencies is None:
            consumed_approval = self._approvals.get_by_id(approval.payload["approval_id"])
        if consumed_approval != consumed:
            raise ToolInvocationPersistenceError("tool_invocation_approval_missing")
        if dependencies is None:
            move = self._runtime.get_move(reservation.payload["move_id"])
        if (
            move is None
            or move.run_id != approval.payload["run_id"]
            or move.move_type != TOOL_INVOCATION_MOVE_TYPE
            or move.payload
            != tool_invocation_move_metadata(invocation_id=invocation_id, approval=approval)
            or check_move_state
            and move.state
            is not (MoveState.COMPLETED if settlement is not None else MoveState.RUNNING)
        ):
            raise ToolInvocationPersistenceError("tool_invocation_move_mismatch")
        return ToolInvocationRecord(
            reservation, dispatch, settlement, move, rows[0]["id"], dispatch_id, settlement_id
        )

    def create_reserved(
        self, *, scope: TransactionScope, reservation: ToolInvocationReservation
    ) -> ToolInvocationRecord:
        with self._mutation(scope):
            exact = ToolInvocationReservation(reservation.payload)
            self.require_oauth_fence(exact)
            approved = exact.approval
            require_unused_reservation(
                self, exact, dialect="sqlite", implementations=_READBACK_READERS
            )
            from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
                confirmed_reservation_prefix,
            )

            if not confirmed_reservation_prefix(self, exact):
                self._require_live(exact)
                self._require_new_move_prefix(exact)
            self._require_budget(exact)
            if approved.delegated:
                self._approvals._delegations.require_available(
                    approved, now=exact.payload["issued_at"]
                )
            if approved.remembered:
                self._approvals._remembered.require_operation(approved, current=True)
            from branespace.data_layer.common.agent_custody.tool_invocations.reservation import (
                publish_consumed_reservation,
            )

            if not publish_consumed_reservation(self, scope, exact, _participants):
                event = self._events.append(
                    event_type=TOOL_INVOCATION_RESERVED_EVENT,
                    source=TOOL_INVOCATION_EVENT_SOURCE,
                    actor_id=approved.actor_id,
                    payload=exact.reserved_fact(),
                )
                self._branes.create_brane(
                    brane_id=exact.payload["invocation_id"],
                    brane_type=TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
                    source_event_id=event.id,
                )
                self._relations.create_relation(
                    relation_id=exact.payload["invocation_id"],
                    relation_type=TOOL_INVOCATION_RELATION_TYPE,
                    participants=_participants(exact, event.id),
                    source_event_id=event.id,
                )
                self._approvals.compare_and_set(
                    scope=scope,
                    expected=approved,
                    replacement=approved.transition(
                        "consumed", expected_revision=2, now=exact.payload["issued_at"]
                    ),
                    transitioned_at=exact.payload["issued_at"],
                    reservation=exact,
                )
            result = final_invocation_record(
                self,
                exact.payload["invocation_id"],
                dialect="sqlite",
                implementations=_READBACK_READERS,
            )
            if result is None or result.reservation != exact or result.revision != 1:
                raise ToolInvocationPersistenceError("tool_reservation_readback_uncertain")
            return result

    def mark_dispatch_started(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        dispatched_at: str,
        protected_resource_dispatch: Mapping[str, Any] | None = None,
    ) -> ToolInvocationRecord:
        with self._mutation(scope):
            current = transition_prefix(
                self, expected, settling=False, dialect="sqlite", implementations=_READBACK_READERS
            )
            self.require_oauth_fence(current.reservation)
            fact = tool_invocation_dispatch_fact(
                current.reservation,
                dispatched_at=dispatched_at,
                protected_resource_dispatch=protected_resource_dispatch,
            )
            self._events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=current.reservation.approval.actor_id,
                payload=fact,
            )
            result = final_invocation_record(
                self,
                current.reservation.payload["invocation_id"],
                dialect="sqlite",
                implementations=_READBACK_READERS,
            )
            if result is None or result.dispatch != fact:
                raise ToolInvocationPersistenceError("tool_dispatch_readback_uncertain")
            return result

    def require_oauth_fence(self, reservation):
        if reservation.approval.payload["authentication_class"] == "oauth_bearer":
            from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
                require_resource_reservation,
            )

            with (
                nullcontext()
                if self._connection.in_transaction
                else sqlite_read_snapshot(self._connection, transactions=self._transactions)
            ):
                require_resource_reservation(
                    self._connection, self._transactions, reservation, kind="tool"
                )

    def prepare_oauth_fences(self, *, scope, operation_fields):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            prepare_resource_fences,
        )

        self._transactions.require_active_for_connection(scope, connection=self._connection)
        return prepare_resource_fences(
            self._connection, self._transactions, operation_fields, kind="tool"
        )

    def invalidate_oauth_recipient(self, *, scope, expected, require_evidence):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            invalidate_tool_recipient,
        )

        return invalidate_tool_recipient(
            self._connection,
            self._transactions,
            scope=scope,
            expected=expected,
            require_evidence=require_evidence,
        )

    def inspect_oauth_recipient_rejection(self, invocation_id):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            inspect_tool_recipient_rejection,
        )

        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            return inspect_tool_recipient_rejection(
                self._connection, self._transactions, invocation_id
            )

    def close_credential_custody(self, *, scope, expected, closure_method, require_evidence):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            close_tool_credential_custody,
        )

        return close_tool_credential_custody(
            self._connection,
            self._transactions,
            scope=scope,
            expected=expected,
            closure_method=closure_method,
            require_evidence=require_evidence,
        )

    def inspect_credential_custody_closure(self, invocation_id, *, required=True):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            inspect_tool_custody_closure,
        )

        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            return inspect_tool_custody_closure(
                self._connection, self._transactions, invocation_id, required=required
            )

    def record_settlement(
        self,
        *,
        scope: TransactionScope,
        expected: ToolInvocationRecord,
        observation: ToolObservation,
        response_admission_digest: str | None,
        result_bytes: int,
        settled_at: str,
    ) -> ToolInvocationRecord:
        with self._mutation(scope):
            # The app has completed the Move inside this same transaction.
            current = transition_prefix(
                self, expected, settling=True, dialect="sqlite", implementations=_READBACK_READERS
            )
            fact = tool_invocation_settlement_fact(
                current.reservation,
                observation=observation,
                dispatched=current.dispatch is not None,
                response_admission_digest=response_admission_digest,
                result_bytes=result_bytes,
                settled_at=settled_at,
            )
            self._events.append(
                event_type=TOOL_INVOCATION_SETTLED_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=current.reservation.approval.actor_id,
                payload=fact,
            )
            result = final_invocation_record(
                self,
                current.reservation.payload["invocation_id"],
                dialect="sqlite",
                implementations=_READBACK_READERS,
            )
            if result is None or result.settlement != fact:
                raise ToolInvocationPersistenceError("tool_settlement_readback_uncertain")
            return result

    def _require_current(
        self, expected: ToolInvocationRecord, *, check_move_state: bool = True, _acquired=None
    ) -> ToolInvocationRecord:
        if type(expected) is not ToolInvocationRecord:
            raise ToolInvocationPersistenceError("tool_invocation_record_invalid")
        current = self._read(
            expected.reservation.payload["invocation_id"],
            check_move_state=check_move_state,
            **({} if _acquired is None else {"_acquired": _acquired}),
        )
        if current is not None and not check_move_state:
            # T2 has just completed this exact Move in the caller's transaction.
            # Compare every other acknowledged field; only that transition and
            # its update timestamp can differ before the settlement fact exists.
            if (
                expected.move.state is not MoveState.RUNNING
                or current.move.state is not MoveState.COMPLETED
            ):
                raise ToolInvocationPersistenceError("tool_invocation_compare_and_set_lost")
            expected = replace(
                expected,
                move=replace(
                    expected.move, state=MoveState.COMPLETED, updated_at=current.move.updated_at
                ),
            )
        if current is None or current != expected:
            raise ToolInvocationPersistenceError("tool_invocation_compare_and_set_lost")
        return current

    def _require_live(
        self, reservation: ToolInvocationReservation, *, move_state: str = "running"
    ) -> None:
        value = reservation.approval.payload
        row = self._connection.execute(
            """SELECT m.id FROM moves m JOIN runs r ON r.id = m.run_id JOIN jobs j ON j.id = r.job_id
               JOIN moves source ON source.run_id = r.id
               WHERE m.id = ? AND r.id = ? AND j.id = ? AND source.id = ?
               AND m.state = ? AND r.state = 'running' AND j.state = 'running'
               AND source.state = 'completed' AND source.move_type = 'agent.run.model_inference.v1'""",
            (
                reservation.payload["move_id"],
                value["run_id"],
                value["job_id"],
                value["source_model_move_id"],
                move_state,
            ),
        ).fetchone()
        if row is None:
            raise ToolInvocationPersistenceError("tool_invocation_parent_not_live")

    def _require_new_move_prefix(self, reservation: ToolInvocationReservation) -> None:
        approved = reservation.approval
        moves = self._runtime.list_moves_for_run(approved.payload["run_id"])
        if (
            len(moves) < 2
            or moves[-1].id != reservation.payload["move_id"]
            or moves[-2].id != approved.payload["source_model_move_id"]
            or any(move.sequence != index for index, move in enumerate(moves, 1))
            or any(move.state is not MoveState.COMPLETED for move in moves[:-1])
            or moves[-1].payload
            != tool_invocation_move_metadata(
                invocation_id=reservation.payload["invocation_id"], approval=approved
            )
            or moves[-1].move_type != TOOL_INVOCATION_MOVE_TYPE
        ):
            raise ToolInvocationPersistenceError("tool_invocation_prefix_invalid")

    def _require_budget(self, reservation: ToolInvocationReservation) -> None:
        approval = reservation.approval.payload
        with pending_history_inputs(
            self,
            dialect="sqlite",
            implementations=_PENDING_HISTORY_READERS,
            reservations_query=_PENDING_RESERVATIONS_QUERY,
        ) as inputs:
            ordinal = self._available_call_ordinal(
                job_id=approval["job_id"],
                run_id=approval["run_id"],
                worker_generation=approval["worker_generation"],
                source_model_move_id=approval["source_model_move_id"],
                proposal_id=approval["proposal_id"],
                binding_digest=approval["saved_profile_tool_binding_digest"],
                limits=RunToolLimits(reservation.payload["limits"]),
                argument_bytes=reservation.payload["argument_bytes"],
                result_limit_bytes=reservation.payload["result_limit_bytes"],
                pending_move_id=reservation.payload["move_id"],
                nonce=reservation.payload["nonce"],
                **({} if inputs is None else {"_history_inputs": inputs}),
            )
        if approval["call_ordinal"] != ordinal:
            raise ToolInvocationPersistenceError("tool_call_budget_exhausted")

    def available_call_ordinal(
        self,
        *,
        job_id: str,
        run_id: str,
        worker_generation: str,
        source_model_move_id: str,
        proposal_id: str,
        binding_digest: str,
        limits: RunToolLimits,
        argument_bytes: int,
        result_limit_bytes: int,
    ) -> int:
        """Read a complete settled prefix before presenting one proposed operation.

        This reserves nothing. Admission repeats the same check with the actual
        new Move in the approval-consumption transaction. Orphan Moves, reused
        proposals, unsettled effects, and exhausted/disabled lanes are not a
        safe empty prefix.
        """
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
            pending_history_inputs(
                self,
                dialect="sqlite",
                implementations=_PENDING_HISTORY_READERS,
                reservations_query=_PENDING_RESERVATIONS_QUERY,
            ) as inputs,
        ):
            return self._available_call_ordinal(
                job_id=job_id,
                run_id=run_id,
                worker_generation=worker_generation,
                source_model_move_id=source_model_move_id,
                proposal_id=proposal_id,
                binding_digest=binding_digest,
                limits=limits,
                argument_bytes=argument_bytes,
                result_limit_bytes=result_limit_bytes,
                **({} if inputs is None else {"_history_inputs": inputs}),
            )

    def _available_call_ordinal(
        self,
        *,
        job_id,
        run_id,
        worker_generation,
        source_model_move_id,
        proposal_id,
        binding_digest,
        limits,
        argument_bytes,
        result_limit_bytes,
        pending_move_id=None,
        nonce=None,
        _history_inputs=None,
    ):
        for identity in (job_id, run_id, worker_generation, source_model_move_id, proposal_id):
            require_correlation_id(identity)
        require_digest(binding_digest)
        acquired = None
        if _history_inputs is None:
            rejected = (
                self._connection.execute(
                    _PENDING_REJECTION_QUERY,
                    (TOOL_PROPOSAL_REJECTED_EVENT, source_model_move_id),
                ).fetchone()
                is not None
            )
        else:
            acquired = _history_inputs.acquire(
                run_id=run_id,
                job_id=job_id,
                rejection=(source_model_move_id, _PENDING_REJECTION_QUERY),
            )
            rejected = _history_inputs.rejected()
        if rejected:
            raise ToolInvocationPersistenceError("tool_proposal_already_rejected")
        if (
            type(limits) is not RunToolLimits
            or type(argument_bytes) is not int
            or not 2 <= argument_bytes <= MAX_ARGUMENT_BYTES
            or type(result_limit_bytes) is not int
            or not 1 <= result_limit_bytes <= MAX_RESULT_BYTES
        ):
            raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
        limits = limits.payload
        rows = (
            acquired
            if acquired is not None
            else self._connection.execute(
                _PENDING_RESERVATIONS_QUERY,
                (
                    TOOL_INVOCATION_EVENT_SOURCE,
                    TOOL_INVOCATION_RESERVED_EVENT,
                    run_id,
                    MAX_TOOL_CALLS + 1,
                ),
            ).fetchall()
        )
        if len(rows) >= MAX_TOOL_CALLS:
            raise ToolInvocationPersistenceError("tool_call_budget_exhausted")
        previous = read_invocation_history(
            self, rows, dialect="sqlite", implementations=_READBACK_READERS
        )
        for record in previous:
            if (
                record is None
                or record.settlement is None
                or record.settlement["recovery"] == "stop"
                or record.reservation.payload["limits"] != limits
                or (nonce is not None and record.reservation.payload["nonce"] == nonce)
                or tuple(
                    record.reservation.approval.payload[key]
                    for key in ("job_id", "run_id", "worker_generation")
                )
                != (job_id, run_id, worker_generation)
                or record.reservation.approval.payload["proposal_id"] == proposal_id
            ):
                raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
        expected_moves = {record.reservation.payload["move_id"] for record in previous}
        if pending_move_id is not None:
            expected_moves.add(pending_move_id)
        moves, run, job = read_budget_parents(
            self,
            run_id,
            job_id,
            _history_inputs,
            _PENDING_HISTORY_READERS,
            pending_move_id=pending_move_id,
        )
        completed_prefix = moves if pending_move_id is None else moves[:-1]
        if (
            run is None
            or job is None
            or run.job_id != job_id
            or run.state is not RunState.RUNNING
            or job.state is not JobState.RUNNING
            or not completed_prefix
            or completed_prefix[-1].id != source_model_move_id
            or completed_prefix[-1].move_type != "agent.run.model_inference.v1"
            or any(move.state is not MoveState.COMPLETED for move in completed_prefix)
            or any(move.sequence != index for index, move in enumerate(moves, 1))
        ):
            raise ToolInvocationPersistenceError("tool_invocation_parent_not_live")
        actual_moves = {move.id for move in moves if move.move_type == TOOL_INVOCATION_MOVE_TYPE}
        if expected_moves != actual_moves:
            raise ToolInvocationPersistenceError("tool_run_move_prefix_unconfirmed")
        selected = [
            item
            for item in previous
            if item.reservation.approval.payload["saved_profile_tool_binding_digest"]
            == binding_digest
        ]
        if any(
            item.settlement["recovery"] in ("tool_disabled_for_run", "user_action_required")
            for item in selected
        ):
            raise ToolInvocationPersistenceError("tool_disabled_for_run")
        per_tool = next(
            (item for item in limits["per_tool"] if item["binding_digest"] == binding_digest), None
        )
        if per_tool is None:
            raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
        for records, bounds in ((previous, limits), (selected, per_tool)):
            if (
                len(records) + 1 > bounds["maximum_calls"]
                or sum(item.reservation.payload["argument_bytes"] for item in records)
                + argument_bytes
                > bounds["maximum_argument_bytes"]
                or sum(item.settlement["result_bytes"] for item in records) + result_limit_bytes
                > bounds["maximum_result_bytes"]
            ):
                raise ToolInvocationPersistenceError("tool_run_budget_exhausted")
        return len(previous) + 1

    @contextmanager
    def _read_boundary(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.Error, ValueError, KeyError, TypeError:
            raise ToolInvocationPersistenceError(
                "tool_invocation_persistence_unavailable"
            ) from None

    @contextmanager
    def _mutation(self, scope: TransactionScope) -> Iterator[None]:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
            invocation_fragment_owner,
        )
        from branespace.data_layer.common.transactions.phase import poison_failed_fragment

        phase = invocation_fragment_owner(self, scope)
        if phase is not None:
            with self._read_boundary(), poison_failed_fragment(phase):
                yield
            return
        with self._read_boundary():
            self._connection.execute("SAVEPOINT agent_tool_invocation_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT agent_tool_invocation_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT agent_tool_invocation_mutation")
                    self._connection.execute("RELEASE SAVEPOINT agent_tool_invocation_mutation")
                except sqlite3.Error:
                    raise ToolInvocationPersistenceError(
                        "tool_invocation_rollback_uncertain"
                    ) from None
                raise


def _participants(
    reservation: ToolInvocationReservation, event_id: str
) -> tuple[RelationParticipant, ...]:
    approval = reservation.approval.payload
    return tuple(
        RelationParticipant(role=role, target_type=kind, target_id=identity, position=index)
        for index, (role, kind, identity) in enumerate(
            (
                ("invocation", RelationTargetType.BRANE, reservation.payload["invocation_id"]),
                ("tool_move", RelationTargetType.MOVE, reservation.payload["move_id"]),
                ("source_model_move", RelationTargetType.MOVE, approval["source_model_move_id"]),
                ("run", RelationTargetType.RUN, approval["run_id"]),
                ("operation_approval", RelationTargetType.BRANE, approval["approval_id"]),
                ("reservation_event", RelationTargetType.EVENT, event_id),
            ),
            1,
        )
    )


_READBACK_READERS = graph_reader_implementations(
    SQLiteToolInvocationStore,
    SQLiteToolOperationApprovalStore,
    SQLiteBraneStore,
    SQLiteBraneStore,
    SQLiteRelationStore,
    SQLiteRuntimeStore,
    SQLiteToolDelegationStore,
    SQLiteRememberedToolApprovalStore,
    SQLiteEventStore,
    SQLiteBraneStore,
    SQLiteEventStore,
    SQLiteBraneStore,
)


_PENDING_REJECTION_QUERY = (
    "SELECT 1 FROM events WHERE event_type = ?\n"
    "               AND json_extract(payload_json, '$.source_model_move_id') = ? LIMIT 1"
)
_PENDING_RESERVATIONS_QUERY = (
    "SELECT json_extract(payload_json, '$.invocation_id') AS invocation_id FROM events\n"
    "               WHERE source = ? AND event_type = ? AND json_extract(payload_json, "
    "'$.run_id') = ?\n"
    "               ORDER BY sequence LIMIT ?"
)
_PENDING_HISTORY_READERS = capture_history_readers(
    SQLiteToolInvocationStore,
    SQLiteRuntimeStore,
    _READBACK_READERS,
)


_INVOCATION_NATIVE_IMPLEMENTATIONS = capture_command_implementations(globals())
