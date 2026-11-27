"""Bounded canonical acquisition consent on a selected MySQL session."""

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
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


class MySQLComputerArtifactApprovalStore:
    def __init__(self, connection, transactions, *, events, branes, history, expected_history=None):
        self._connection, self._transactions = (connection, transactions)
        self._events, self._branes = (events, branes)
        self._history, self._expected_history = (history, expected_history)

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
        with authority_snapshot(self._connection, self._transactions):
            history = self._current()
            rows = native_rows(
                self._connection,
                (
                    "SELECT id, source, payload_json, sequence FROM events WHERE "
                    "event_type = %(1)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.approval_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.approval_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE "
                    "WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.approval_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.approval_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s AND "
                    "(CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.approval_id')) COLLATE "
                    "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                    "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                    "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.approval_id')) COLLATE "
                    "utf8mb4_0900_bin)) END) = 'string' ORDER BY sequence LIMIT 4"
                ),
                (ARTIFACT_APPROVAL_EVENT_TYPE, approval_id),
            )
            if len(rows) > 3:
                self._invalid()
            current = None
            for row in rows:
                if row["source"] != ARTIFACT_APPROVAL_EVENT_SOURCE:
                    self._invalid()
                current = replay_artifact_approval(
                    current, parse_bounded_json(row["payload_json"], maximum_bytes=32768)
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
            native_row(
                self._connection,
                (
                    "SELECT j.id FROM jobs j JOIN runs r ON r.job_id = j.id WHERE j.id = %(1)s "
                    "AND r.id = %(2)s AND j.state = 'running' AND r.state = 'running'"
                ),
                (record.payload["job_id"], record.payload["run_id"]),
            )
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
