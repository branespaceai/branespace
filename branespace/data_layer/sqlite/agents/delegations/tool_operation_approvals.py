"""Transactional Agent-tool approval projections rebuilt from closed event records."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext

from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
    final_approval_snapshot,
    read_approval_snapshot,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    SQLiteRememberedToolApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_delegations import (
    SQLiteToolDelegationStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    ToolOperationApproval,
    replay_tool_approval_transition,
    tool_approval_transition_fact,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RESERVED_EVENT,
    ToolInvocationReservation,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    AgentToolContractValidationError,
    require_correlation_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalCompareAndSetError as ToolApprovalCompareAndSetError,
)
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalPersistenceError as ToolApprovalPersistenceError,
)


class SQLiteToolOperationApprovalStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions
        self._events = SQLiteEventStore(connection, transactions=transactions)
        self._branes = SQLiteBraneStore(connection)
        self._delegations = SQLiteToolDelegationStore(connection, transactions=transactions)
        self._remembered = SQLiteRememberedToolApprovalStore(connection, transactions=transactions)

    @property
    def remembered(self):
        return self._remembered

    @property
    def delegations(self):
        return self._delegations

    def list_for_run(self, run_id: str) -> tuple[ToolOperationApproval, ...]:
        """Bounded canonical approval inventory; mutable rows cannot add authority."""
        require_correlation_id(run_id)
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            rows = self._connection.execute(
                """SELECT source, json_extract(payload_json, '$.approval_id') AS approval_id
                   FROM events WHERE event_type = ? AND json_extract(payload_json, '$.run_id') = ?
                   ORDER BY sequence LIMIT ?""",
                (TOOL_APPROVAL_EVENT_TYPE, run_id, MAX_PROPOSALS * 3 + 1),
            ).fetchall()
            ids = tuple(dict.fromkeys(row["approval_id"] for row in rows))
            if (
                len(rows) > MAX_PROPOSALS * 3
                or len(ids) > MAX_PROPOSALS
                or any(row["source"] != TOOL_APPROVAL_EVENT_SOURCE for row in rows)
            ):
                raise ToolApprovalPersistenceError("approval_run_history_invalid")
            records = tuple(self.get_by_id(approval_id) for approval_id in ids)
            projected = self._connection.execute(
                "SELECT approval_id FROM agent_tool_operation_approvals WHERE run_id = ? LIMIT ?",
                (run_id, MAX_PROPOSALS + 1),
            ).fetchall()
            if {row["approval_id"] for row in projected} != set(ids) or any(
                record is None or record.payload["run_id"] != run_id for record in records
            ):
                raise ToolApprovalPersistenceError("approval_run_history_invalid")
            return records

    def get_by_id(self, approval_id: str) -> ToolOperationApproval | None:
        require_correlation_id(approval_id)
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            acquired = read_approval_snapshot(
                self,
                approval_id,
                dialect="sqlite",
                implementations=_APPROVAL_READERS,
                lineage_sql=_APPROVAL_LINEAGE_SQL,
            )
            if acquired is not NotImplemented:
                return acquired
            canonical, latest, first = self._lineage(approval_id)
            row = self._connection.execute(
                "SELECT * FROM agent_tool_operation_approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if canonical is None:
                if row is not None:
                    raise ToolApprovalPersistenceError("approval_event_lineage_missing")
                return None
            self._require_brane(approval_id, first, canonical.payload["schema_id"])
            if canonical.delegated:
                self._delegations.require_operation(canonical)
            if canonical.remembered:
                self._remembered.require_operation(canonical)
            if row is None:
                raise ToolApprovalPersistenceError("approval_projection_missing")
            projected = ToolOperationApproval(
                parse_bounded_json(row["record_json"], maximum_bytes=16_384, require_canonical=True)
            )
            if (
                projected.payload != canonical.payload
                or row["source_event_id"] != latest
                or row["record_digest"] != canonical.digest
                or any(
                    row[key] != canonical.payload[key]
                    for key in (
                        "approval_id",
                        "run_id",
                        "source_model_move_id",
                        "state",
                        "revision",
                    )
                )
            ):
                raise ToolApprovalPersistenceError("approval_projection_mismatch")
            return canonical

    def source_event_id(self, approval: ToolOperationApproval) -> str:
        if type(approval) is not ToolOperationApproval:
            raise ToolApprovalPersistenceError("approval_record_invalid")
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions),
        ):
            if self.get_by_id(approval.payload["approval_id"]) != approval:
                raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")
            _, event_id, _ = self._lineage(approval.payload["approval_id"])
            if event_id is None:
                raise ToolApprovalPersistenceError("approval_event_lineage_missing")
            return event_id

    def create_prepared(
        self, *, scope: TransactionScope, approval: ToolOperationApproval
    ) -> ToolOperationApproval:
        return self._create(scope=scope, approval=approval, delegated=False)

    def create_delegated_approved(self, *, scope, approval):
        """Derive an operation from published initial consent, without a new human decision."""
        return self._create(scope=scope, approval=approval, delegated=True)

    def _create(self, *, scope, approval, delegated):
        with self._mutation(scope):
            if (
                type(approval) is not ToolOperationApproval
                or approval.derived != delegated
                or approval.payload["state"] != ("approved" if delegated else "prepared")
            ):
                raise ToolApprovalPersistenceError("approval_initial_state_invalid")
            existing = self.get_by_id(approval.payload["approval_id"])
            if existing is not None:
                _, _, first = self._lineage(approval.payload["approval_id"])
                event = self._events.get_event(first)
                if event is None or event.payload["record_digest"] != approval.digest:
                    raise ToolApprovalCompareAndSetError("approval_identity_reused")
                return existing
            self._require_live_parents(approval)
            if approval.delegated:
                self._delegations.require_available(approval, now=approval.payload["issued_at"])
            if approval.remembered:
                self._remembered.require_operation(approval, current=True)
            event = self._events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id=approval.actor_id,
                payload=tool_approval_transition_fact(
                    None, approval, transitioned_at=approval.payload["issued_at"]
                ),
            )
            self._branes.create_brane(
                brane_id=approval.payload["approval_id"],
                brane_type=approval.payload["schema_id"],
                source_event_id=event.id,
            )
            self._insert_projection(approval, event.id)
            return self._readback(approval)

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: ToolOperationApproval,
        replacement: ToolOperationApproval,
        transitioned_at: str,
        reservation: ToolInvocationReservation | None = None,
    ) -> ToolOperationApproval:
        if isinstance(transitioned_at, str):
            transitioned_at = str.__str__(transitioned_at)
        with self._mutation(scope):
            if (
                type(expected) is not ToolOperationApproval
                or type(replacement) is not ToolOperationApproval
            ):
                raise ToolApprovalPersistenceError("approval_record_invalid")
            expected.require_successor(replacement, now=transitioned_at)
            if replacement.payload["state"] == "consumed":
                self._require_reserved_invocation(expected, reservation)
            elif reservation is not None:
                raise ToolApprovalPersistenceError("approval_reservation_not_applicable")
            current = self.get_by_id(expected.payload["approval_id"])
            if current is None or current.payload != expected.payload:
                raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")
            if replacement.payload["state"] == "approved":
                self._require_live_parents(replacement)
            event = self._events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id=replacement.actor_id,
                payload=tool_approval_transition_fact(
                    expected, replacement, transitioned_at=transitioned_at
                ),
            )
            self._update_projection(expected, replacement, event.id)
            return self._readback(replacement)

    def _update_projection(self, expected, replacement, event_id):
        changed = self._connection.execute(
            """UPDATE agent_tool_operation_approvals
               SET state = ?, revision = ?, record_digest = ?, record_json = ?, source_event_id = ?
               WHERE approval_id = ? AND revision = ? AND record_digest = ?""",
            (
                replacement.payload["state"],
                replacement.payload["revision"],
                replacement.digest,
                self._record_json(replacement),
                event_id,
                expected.payload["approval_id"],
                expected.payload["revision"],
                expected.digest,
            ),
        )
        if changed.rowcount != 1:
            raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")

    def _require_reserved_invocation(
        self, approved: ToolOperationApproval, reservation: ToolInvocationReservation | None
    ) -> None:
        if type(reservation) is not ToolInvocationReservation:
            raise ToolApprovalPersistenceError(
                "approval_consumption_requires_atomic_invocation_reservation"
            )
        row = self._connection.execute(
            "WITH reserved AS (SELECT payload_json FROM events WHERE source = ? AND event_type = ? AND "
            "json_extract(payload_json, '$.invocation_id') = ? LIMIT 2), live_parent AS (SELECT m.id "
            "FROM moves m JOIN runs r ON r.id = m.run_id JOIN jobs j ON j.id = r.job_id WHERE m.id = ? "
            "AND r.id = ? AND j.id = ? AND m.move_type = 'agent.run.tool_invocation.v1' AND m.state = "
            "'running' AND r.state = 'running' AND j.state = 'running') SELECT reserved.payload_json, "
            "CASE WHEN EXISTS (SELECT 1 FROM live_parent) THEN 1 ELSE 0 END AS parent_live FROM reserved",
            (
                TOOL_INVOCATION_EVENT_SOURCE,
                TOOL_INVOCATION_RESERVED_EVENT,
                reservation.payload["invocation_id"],
                reservation.payload["move_id"],
                approved.payload["run_id"],
                approved.payload["job_id"],
            ),
        ).fetchall()
        if (
            len(row) != 1
            or reservation.approval != approved
            or ToolInvocationReservation.from_reserved_fact(
                parse_bounded_json(row[0]["payload_json"], maximum_bytes=49_152)
            )
            != reservation
        ):
            raise ToolApprovalPersistenceError("approval_reservation_missing")
        if row[0]["parent_live"] != 1:
            raise ToolApprovalPersistenceError("approval_reservation_parent_not_live")

    def rebuild_projection(
        self, *, scope: TransactionScope, approval_id: str
    ) -> ToolOperationApproval:
        """Replay without granting, approving, dispatching, or renewing anything."""
        approval_id = str.__str__(require_correlation_id(approval_id))
        with self._mutation(scope):
            canonical, latest, first = self._lineage(approval_id)
            if canonical is None:
                raise ToolApprovalPersistenceError("approval_event_lineage_missing")
            brane = self._branes.get_brane(approval_id)
            if brane is None:
                self._branes.create_brane(
                    brane_id=approval_id,
                    brane_type=canonical.payload["schema_id"],
                    source_event_id=first,
                )
            else:
                self._require_brane(approval_id, first, canonical.payload["schema_id"])
            self._connection.execute(
                "DELETE FROM agent_tool_operation_approvals WHERE approval_id = ?", (approval_id,)
            )
            self._insert_projection(canonical, latest)
            return self._readback(canonical)

    def _lineage(
        self, approval_id: str
    ) -> tuple[ToolOperationApproval | None, str | None, str | None]:
        rows = self._connection.execute(
            _APPROVAL_LINEAGE_SQL,
            (TOOL_APPROVAL_EVENT_SOURCE, TOOL_APPROVAL_EVENT_TYPE, approval_id),
        ).fetchall()
        if len(rows) > 3:
            raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
        current = None
        for row in rows:
            fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
            current = replay_tool_approval_transition(current, fact)
            if current.payload["approval_id"] != approval_id:
                raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
        return current, rows[-1]["id"] if rows else None, rows[0]["id"] if rows else None

    def _require_brane(self, approval_id: str, first_event_id: str | None, schema_id: str) -> None:
        brane = self._branes.get_brane(approval_id)
        if (
            brane is None
            or brane.brane_type != schema_id
            or brane.source_event_id != first_event_id
        ):
            raise ToolApprovalPersistenceError("approval_brane_mismatch")

    def _require_live_parents(self, approval: ToolOperationApproval) -> None:
        value = approval.payload
        row = self._connection.execute(
            """SELECT j.id FROM jobs j JOIN runs r ON r.job_id = j.id JOIN moves m ON m.run_id = r.id
               WHERE j.id = ? AND r.id = ? AND m.id = ? AND j.state = 'running' AND r.state = 'running'
               AND m.state = 'completed' AND m.move_type = 'agent.run.model_inference.v1'""",
            (value["job_id"], value["run_id"], value["source_model_move_id"]),
        ).fetchone()
        if row is None:
            raise ToolApprovalPersistenceError("approval_parent_not_live")

    def _insert_projection(self, approval: ToolOperationApproval, event_id: str) -> None:
        value = approval.payload
        self._connection.execute(
            """INSERT INTO agent_tool_operation_approvals
               (approval_id, run_id, source_model_move_id, state, revision, record_digest, record_json, source_event_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                value["approval_id"],
                value["run_id"],
                value["source_model_move_id"],
                value["state"],
                value["revision"],
                approval.digest,
                self._record_json(approval),
                event_id,
            ),
        )

    @staticmethod
    def _record_json(approval: ToolOperationApproval) -> str:
        return canonical_json_bytes(approval.payload).decode("utf-8")

    def _readback(self, expected: ToolOperationApproval) -> ToolOperationApproval:
        persisted = final_approval_snapshot(
            self,
            expected,
            dialect="sqlite",
            implementations=_APPROVAL_READERS,
            lineage_sql=_APPROVAL_LINEAGE_SQL,
        )
        if persisted is None or persisted.payload != expected.payload:
            raise ToolApprovalPersistenceError("approval_readback_uncertain")
        return persisted

    @contextmanager
    def _read_boundary(self) -> Iterator[None]:
        try:
            yield
        except sqlite3.Error, AgentToolContractValidationError, KeyError, TypeError:
            raise ToolApprovalPersistenceError("approval_persistence_unavailable") from None

    @contextmanager
    def _mutation(self, scope: TransactionScope) -> Iterator[None]:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
            invocation_fragment_owner,
        )
        from branespace.data_layer.common.transactions.phase import (
            poison_failed_fragment,
            repository_write,
        )

        phase = invocation_fragment_owner(self, scope)
        if phase is not None:
            with self._read_boundary(), poison_failed_fragment(phase):
                yield
            return
        with repository_write(self, scope), self._read_boundary():
            self._connection.execute("SAVEPOINT agent_tool_approval_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT agent_tool_approval_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT agent_tool_approval_mutation")
                    self._connection.execute("RELEASE SAVEPOINT agent_tool_approval_mutation")
                except sqlite3.Error:
                    raise ToolApprovalPersistenceError("approval_rollback_uncertain") from None
                raise


_APPROVAL_LINEAGE_SQL = (
    "SELECT id, payload_json FROM events WHERE source = ? AND event_type = ?\n               AND "
    "json_extract(payload_json, '$.approval_id') = ? ORDER BY sequence LIMIT 4"
)
_APPROVAL_READERS = graph_reader_implementations(SQLiteToolOperationApprovalStore, SQLiteBraneStore)
