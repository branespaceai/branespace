"""Bounded canonical approval replay; no second mutable authority store."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_BRANE_TYPE,
    ARTIFACT_APPROVAL_EVENT_SOURCE,
    ARTIFACT_APPROVAL_EVENT_TYPE,
    ComputerArtifactApproval,
    artifact_approval_fact,
    replay_artifact_approval,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.computer.artifact_approvals import (
    ComputerArtifactApprovalPersistenceError,
)


class SQLiteComputerArtifactApprovalStore:
    def __init__(self, connection, *, transactions):
        self._connection, self._transactions = connection, transactions
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)

    def get_by_id(self, approval_id):
        require_correlation_id(approval_id)
        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            rows = self._connection.execute(
                """SELECT id, source, payload_json FROM events WHERE event_type = ?
                   AND json_extract(payload_json, '$.approval_id') = ? ORDER BY sequence LIMIT 4""",
                (ARTIFACT_APPROVAL_EVENT_TYPE, approval_id),
            ).fetchall()
            if len(rows) > 3:
                self._invalid()
            current = None
            for row in rows:
                if row["source"] != ARTIFACT_APPROVAL_EVENT_SOURCE:
                    self._invalid()
                current = replay_artifact_approval(
                    current, parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
                )
                if current.payload["approval_id"] != approval_id:
                    self._invalid()
            brane = self._branes.get_brane(approval_id)
            if current is None:
                if brane is not None:
                    self._invalid()
            elif (
                brane is None
                or brane.brane_type != ARTIFACT_APPROVAL_BRANE_TYPE
                or brane.source_event_id != rows[0]["id"]
            ):
                self._invalid()
            return current

    def create_prepared(self, *, scope, approval, actor_id):
        with self._mutation(scope):
            if (
                type(approval) is not ComputerArtifactApproval
                or approval.payload["state"] != "prepared"
            ):
                self._invalid()
            if self.get_by_id(approval.payload["approval_id"]) is not None:
                self._invalid()
            self._require_live_parents(approval)
            payload = artifact_approval_fact(None, approval, now=approval.payload["issued_at"])
            with repository_write(self, scope):
                event = self._events.append(
                    event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
                    source=ARTIFACT_APPROVAL_EVENT_SOURCE,
                    actor_id=actor_id,
                    payload=payload,
                )
                self._branes.create_brane(
                    brane_id=approval.payload["approval_id"],
                    brane_type=ARTIFACT_APPROVAL_BRANE_TYPE,
                    source_event_id=event.id,
                )
            return self._readback(approval)

    def compare_and_set(self, *, scope, expected, replacement, now, actor_id):
        with self._mutation(scope):
            expected.require_successor(replacement, now=now)
            current = self.get_by_id(expected.payload["approval_id"])
            if current is None or current.payload != expected.payload:
                self._invalid()
            if replacement.payload["state"] in {"approved", "consumed"}:
                self._require_live_parents(replacement)
            payload = artifact_approval_fact(expected, replacement, now=now)
            with repository_write(self, scope):
                self._events.append(
                    event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
                    source=ARTIFACT_APPROVAL_EVENT_SOURCE,
                    actor_id=actor_id,
                    payload=payload,
                )
            return self._readback(replacement)

    def _require_live_parents(self, record):
        row = self._connection.execute(
            """SELECT j.id FROM jobs j JOIN runs r ON r.job_id = j.id
               WHERE j.id = ? AND r.id = ? AND j.state = 'running' AND r.state = 'running'""",
            (record.payload["job_id"], record.payload["run_id"]),
        ).fetchone()
        if row is None:
            self._invalid()

    def _readback(self, record):
        current = self.get_by_id(record.payload["approval_id"])
        if current is None or current.payload != record.payload:
            self._invalid()
        return current

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        # Owner transaction also groups exact currentness and operation/custody admission.
        yield

    @staticmethod
    def _invalid():
        raise ComputerArtifactApprovalPersistenceError("computer_artifact_approval_unavailable")
