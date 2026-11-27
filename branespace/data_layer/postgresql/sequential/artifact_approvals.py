"""Bounded canonical acquisition consent on a selected PostgreSQL session."""

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.runtime.history import history_snapshot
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
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLComputerArtifactApprovalStore:
    def __init__(self, connection, transactions, *, events, branes, history, expected_history=None):
        self._connection, self._transactions = connection, transactions
        self._events, self._branes = events, branes
        self._history, self._expected_history = history, expected_history

    def _current(self, scope=None):
        for participant in (self._events, self._branes, self._history):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError(
                    "Artifact consent participant belongs to another session."
                )
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        return self._history.require_current(self._expected_history, scope=scope)

    def get_by_id(self, approval_id):
        require_correlation_id(approval_id)
        with history_snapshot(self._connection):
            history = self._current()
            rows = self._connection.execute(
                "SELECT id, source, payload_json, sequence FROM events WHERE event_type = %s"
                " AND (payload_json::jsonb->>'approval_id') COLLATE \"C\" = %s"
                " AND jsonb_typeof(payload_json::jsonb->'approval_id') = 'string'"
                " ORDER BY sequence LIMIT 4",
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
            else:
                if (
                    brane is None
                    or brane.brane_type != ARTIFACT_APPROVAL_BRANE_TYPE
                    or brane.source_event_id != rows[0]["id"]
                ):
                    self._invalid()
                self._history.require_fact_history(
                    history.history_id, rows[0]["sequence"], last_sequence=rows[-1]["sequence"]
                )
            return current

    def create_prepared(self, *, scope, approval, actor_id):
        self._current(scope)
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
        self._current(scope)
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
        if (
            self._connection.execute(
                "SELECT j.id FROM jobs j JOIN runs r ON r.job_id = j.id"
                " WHERE j.id = %s AND r.id = %s AND j.state = 'running' AND r.state = 'running'",
                (record.payload["job_id"], record.payload["run_id"]),
            ).fetchone()
            is None
        ):
            self._invalid()

    def _readback(self, record):
        current = self.get_by_id(record.payload["approval_id"])
        if current is None or current.payload != record.payload:
            self._invalid()
        return current

    @staticmethod
    def _invalid():
        raise ComputerArtifactApprovalPersistenceError("computer_artifact_approval_unavailable")
