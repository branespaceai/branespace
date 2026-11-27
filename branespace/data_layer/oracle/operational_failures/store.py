"""Native Oracle projection of kernel-owned operational failure facts."""

from __future__ import annotations

import json

import oracledb

from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.oracle.database.event_queries import (
    execution_identity_match,
    identity_match,
)
from branespace.data_layer.oracle.database.records import insert, project
from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.oracle.database.statements import (
    row as native_row,
)
from branespace.data_layer.oracle.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.operational_failures import (
    OPERATIONAL_FAILURE_EVENT_TYPES,
    OPERATIONAL_FAILURE_SOURCE,
    OperationalFailure,
    OperationalFailureConflict,
    OperationalStatusUnavailable,
    RecoveryRequest,
    identity,
)
from branespace.kernel.services.status.operational import failure_from_event, project_failure_links


def _scope_match(field, parameter):
    # This candidate expression matches the derived scope index. Ambiguous or
    # oversized JSON stays in the fallback bucket for the original predicate.
    candidate = (
        "CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN "
        f"CASE WHEN JSON_EXISTS(payload_json, '$?(@.{field}.type() == \"string\")') THEN "
        f"COALESCE(JSON_VALUE(payload_json, '$.{field}.stringOnly()' "
        "RETURNING VARCHAR2(512) NULL ON ERROR), '?') END ELSE '?' END"
    )
    return f"({candidate}) IN (:{parameter}, '?') AND " + identity_match(field, parameter)


class OracleOperationalFailureStore:
    def __init__(self, connection, transactions) -> None:
        self._connection = connection
        self._transactions = transactions

    def require_ready(self) -> None:
        self._read_ready_projection()

    def _read_ready_projection(self):
        """Revalidate raw facts on every use; reuse only inside an owned read phase."""
        try:
            row = read_observed_record(
                self,
                participant="operational_failures",
                key=("projection_readiness",),
                read=self._read_projection_row,
            )
            if (
                row is None
                or row["event_sequence"] != row["canonical_sequence"]
                or (row["event_sequence"] > 0 and (not row["latest_present"]))
                or (bool(row["active_count"]) != bool(row["active_present"]))
            ):
                raise OperationalStatusUnavailable("operational status projection is incomplete")
        except oracledb.Error:
            raise OperationalStatusUnavailable(
                "operational status projection is unavailable"
            ) from None

        return row

    def _read_projection_row(self):
        row = native_row(
            self._connection,
            "SELECT p.*, (SELECT COALESCE(MAX(sequence),0) FROM events "
            "WHERE source='kernel.operational_failures') AS canonical_sequence, "
            "CASE WHEN EXISTS(SELECT 1 FROM operational_failures f WHERE "
            "f.event_sequence=p.event_sequence) THEN 1 ELSE 0 END AS latest_present, "
            "CASE WHEN EXISTS(SELECT 1 FROM operational_failures WHERE active=1) THEN 1 ELSE 0 END AS "
            "active_present FROM operational_failure_projection p WHERE singleton=1",
        )
        return None if row is None else dict(row)

    def audit(self) -> None:
        with authority_snapshot(self._connection, self._transactions):
            "Explicit startup/rebuild completeness check, excluded from status and prompt reads."
            self.require_ready()
            row = native_row(
                self._connection,
                "SELECT p.*,                 (SELECT COUNT(*) FROM operational_failures) AS actual_episodes,"
                "                 (SELECT COUNT(*) FROM operational_failures WHERE active=1) AS actual_active,"
                "                 (SELECT COUNT(*) FROM operational_failure_observations) AS "
                "actual_observations,                 (SELECT COUNT(*) FROM operational_failure_requests) AS "
                "actual_requests                FROM operational_failure_projection p WHERE singleton=1",
            )
            if any(
                (
                    row[left] != row[right]
                    for left, right in (
                        ("episode_count", "actual_episodes"),
                        ("active_count", "actual_active"),
                        ("observation_count", "actual_observations"),
                        ("request_count", "actual_requests"),
                    )
                )
            ):
                raise OperationalStatusUnavailable("operational status projection is incomplete")

    def get(self, failure_id: str) -> OperationalFailure | None:
        identity(failure_id)
        row = native_row(
            self._connection,
            "SELECT payload_json FROM operational_failures WHERE failure_id=:1",
            (failure_id,),
        )
        return None if row is None else self._decode(row["payload_json"])

    def get_active(self, problem_key: str) -> OperationalFailure | None:
        identity(problem_key)
        row = native_row(
            self._connection,
            "SELECT payload_json FROM operational_failures WHERE problem_key=:1 AND active=1",
            (problem_key,),
        )
        return None if row is None else self._decode(row["payload_json"])

    def latest(self, problem_key: str) -> OperationalFailure | None:
        identity(problem_key)
        row = native_row(
            self._connection,
            "SELECT payload_json FROM operational_failures WHERE problem_key=:1 ORDER BY event_sequence "
            "DESC FETCH FIRST 1 ROW ONLY",
            (problem_key,),
        )
        return None if row is None else self._decode(row["payload_json"])

    def observation_receipt(self, receipt_id: str) -> OperationalFailure | None:
        row = native_row(
            self._connection,
            "SELECT payload_json FROM operational_failure_observations WHERE receipt_id=:1",
            (receipt_id,),
        )
        return None if row is None else self._decode(row["payload_json"])

    def request(self, request_id: str) -> RecoveryRequest | None:
        row = native_row(
            self._connection,
            "SELECT payload_json FROM operational_failure_requests WHERE request_id=:1",
            (request_id,),
        )
        try:
            return None if row is None else RecoveryRequest.from_payload(_json(row["payload_json"]))
        except (TypeError, ValueError, KeyError) as exc:
            raise OperationalStatusUnavailable(
                "operational recovery projection is invalid"
            ) from exc

    def active_count(self) -> int:
        with authority_snapshot(self._connection, self._transactions):
            return self._read_ready_projection()["active_count"]

    def projection_revision(self) -> int:
        with authority_snapshot(self._connection, self._transactions):
            return self._read_ready_projection()["event_sequence"]

    def list_active(self, *, limit: int = 50, after: str = "") -> tuple[OperationalFailure, ...]:
        if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not str:
            raise ValueError("operational failure page is invalid")
        if after:
            identity(after)
        with authority_snapshot(self._connection, self._transactions):
            self.require_ready()
            records = native_rows(
                self._connection,
                "SELECT payload_json FROM operational_failures WHERE active=1 AND (:after_id IS NULL OR "
                "failure_id>:after_id) ORDER BY failure_id FETCH FIRST :limit ROWS ONLY",
                {"after_id": after or None, "limit": limit},
            )
            return tuple(self._decode(record["payload_json"]) for record in records)

    def history(self, failure_id: str, *, limit: int = 50, after: int = 0) -> tuple[Event, ...]:
        identity(failure_id)
        if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not int or (after < 0):
            raise ValueError("operational failure history page is invalid")
        with authority_snapshot(self._connection, self._transactions):
            records = native_rows(
                self._connection,
                "SELECT * FROM events WHERE source='kernel.operational_failures' AND "
                + execution_identity_match("failure_id", "failure_id")
                + " AND sequence>:after_sequence ORDER BY sequence FETCH FIRST :limit ROWS ONLY",
                {"failure_id": failure_id, "after_sequence": after, "limit": limit},
            )
            return tuple(event_from_row(record) for record in records)

    def list_active_for_scope(
        self, *, operation: str, scope_id: str, plugin_id: str, limit: int = 128
    ) -> tuple[OperationalFailure, ...]:
        for value in (operation, scope_id, plugin_id):
            identity(value)
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("operational failure page is invalid")
        with authority_snapshot(self._connection, self._transactions):
            self.require_ready()
            records = native_rows(
                self._connection,
                "SELECT payload_json FROM operational_failures WHERE active=1 AND "
                + _scope_match("observation.operation", "operation")
                + " AND "
                + _scope_match("observation.scope_id", "scope_id")
                + " AND "
                + _scope_match("observation.plugin_id", "plugin_id")
                + " ORDER BY failure_id FETCH FIRST :limit ROWS ONLY",
                {
                    "operation": operation,
                    "scope_id": scope_id,
                    "plugin_id": plugin_id,
                    "limit": limit,
                },
            )
            return tuple(self._decode(record["payload_json"]) for record in records)

    def put(
        self,
        failure: OperationalFailure,
        *,
        event: Event,
        request: RecoveryRequest | None,
        receipt_id: str | None,
    ) -> None:
        self._transactions.require_writable(self._connection)
        with self._transactions.savepoint():
            previous = self.get(failure.failure_id)
            if failure != failure_from_event(event, previous):
                raise OperationalFailureConflict(
                    "operational projection differs from its canonical fact"
                )
            expected_request = event.payload["request"]
            if (
                request
                != (
                    None
                    if expected_request is None
                    else RecoveryRequest.from_payload(expected_request)
                )
                or receipt_id != event.payload["receipt_id"]
            ):
                raise OperationalFailureConflict("operational projection receipt differs")
            previous_request = None if request is None else self.request(request.request_id)
            payload = _encode(failure.payload())
            values = {
                "failure_id": failure.failure_id,
                "problem_key": failure.problem_key,
                "active": int(failure.active),
                "revision": failure.revision,
                "event_sequence": failure.event_sequence,
                "payload_json": payload,
            }
            if previous is None:
                changed = insert(self._connection, "operational_failures", values)
            else:
                changed = native_execute(
                    self._connection,
                    "UPDATE operational_failures SET "
                    "active=:active,revision=:revision,event_sequence=:event_sequence,payload_json=:payload_json "
                    "WHERE failure_id=:failure_id AND problem_key=:problem_key AND revision=:previous_revision",
                    values | {"previous_revision": failure.revision - 1},
                )
            if changed != 1:
                raise OperationalFailureConflict("operational projection revision changed")
            if receipt_id is not None:
                native_execute(
                    self._connection,
                    "INSERT INTO operational_failure_observations VALUES (:1,:2,:3)",
                    (receipt_id, event.sequence, payload),
                )
            if request is not None:
                project(
                    self._connection,
                    self._transactions,
                    "operational_failure_requests",
                    {
                        "request_id": request.request_id,
                        "failure_id": request.failure_id,
                        "event_sequence": event.sequence,
                        "payload_json": _encode(request.payload()),
                    },
                    keys=("request_id",),
                )
            watermark = native_execute(
                self._connection,
                "UPDATE operational_failure_projection SET event_sequence=:1,                "
                "episode_count=episode_count+:2, active_count=active_count+:3,                "
                "observation_count=observation_count+:4, request_count=request_count+:5                WHERE "
                "singleton=1",
                (
                    event.sequence,
                    int(previous is None),
                    int(failure.active) - (0 if previous is None else int(previous.active)),
                    int(receipt_id is not None),
                    int(request is not None and previous_request is None),
                ),
            )
            if watermark != 1:
                raise OperationalStatusUnavailable(
                    "operational projection watermark is unavailable"
                )

    def rebuild(self, events: tuple[Event, ...] | None = None) -> None:
        """Rebuild only from validated canonical facts inside one explicit transaction."""
        with self._transactions.savepoint():
            self._transactions.require_writable(self._connection)
            if events is None:
                rows = native_rows(
                    self._connection,
                    "SELECT * FROM events WHERE source='kernel.operational_failures' ORDER BY sequence",
                )
                events = tuple(event_from_row(row) for row in rows)
            native_execute(self._connection, "DELETE FROM operational_failure_requests")
            native_execute(self._connection, "DELETE FROM operational_failure_observations")
            native_execute(self._connection, "DELETE FROM operational_failures")
            native_execute(self._connection, "DELETE FROM operational_failure_projection")
            native_execute(
                self._connection, "INSERT INTO operational_failure_projection(singleton) VALUES(1)"
            )
            branes = OracleBraneStore(self._connection, self._transactions)
            relations = OracleRelationStore(self._connection, self._transactions)
            last_sequence = 0
            for event in events:
                if event.source != OPERATIONAL_FAILURE_SOURCE:
                    continue
                if (
                    event.event_type not in OPERATIONAL_FAILURE_EVENT_TYPES
                    or event.sequence <= last_sequence
                ):
                    raise ValueError("operational canonical history is invalid")
                current = self.get(event.payload["failure_id"])
                failure = failure_from_event(event, current)
                project_failure_links(event, failure, branes, relations)
                request = event.payload["request"]
                self.put(
                    failure,
                    event=event,
                    request=None if request is None else RecoveryRequest.from_payload(request),
                    receipt_id=event.payload["receipt_id"],
                )
                last_sequence = event.sequence
            self.audit()

    @staticmethod
    def _decode(payload: str) -> OperationalFailure:
        try:
            return OperationalFailure.from_payload(_json(payload))
        except (TypeError, ValueError, KeyError) as exc:
            raise OperationalStatusUnavailable("operational failure projection is invalid") from exc


def _encode(payload: dict) -> str:
    return json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def _json(value):
    return json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)


def event_from_row(row):
    return Event(
        sequence=row["sequence"],
        id=row["id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        source=row["source"],
        payload=_json(row["payload_json"]),
        created_at=row["created_at"],
    )
