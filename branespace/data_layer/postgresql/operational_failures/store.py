"""Native PostgreSQL projection of kernel-owned operational failure facts."""

from __future__ import annotations

import json

import psycopg

from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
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
from branespace.kernel.services.status.operational import (
    failure_from_event,
    project_failure_links,
)


class PostgreSQLOperationalFailureStore:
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
                or (row["event_sequence"] > 0 and not row["latest_present"])
                or bool(row["active_count"]) != bool(row["active_present"])
            ):
                raise OperationalStatusUnavailable("operational status projection is incomplete")
        except psycopg.Error:
            raise OperationalStatusUnavailable(
                "operational status projection is unavailable"
            ) from None

        return row

    def _read_projection_row(self):
        row = self._connection.execute(
            """SELECT p.*,
                (SELECT COALESCE(MAX(sequence),0) FROM events
                    WHERE source='kernel.operational_failures') AS canonical_sequence,
                EXISTS(SELECT 1 FROM operational_failures f
                    WHERE f.event_sequence=p.event_sequence) AS latest_present,
                EXISTS(SELECT 1 FROM operational_failures WHERE active=1) AS active_present
               FROM operational_failure_projection p WHERE singleton=1"""
        ).fetchone()
        return None if row is None else dict(row)

    def audit(self) -> None:
        """Explicit startup/rebuild completeness check, excluded from status and prompt reads."""
        self.require_ready()
        row = self._connection.execute(
            """SELECT p.*,
                (SELECT COUNT(*) FROM operational_failures) AS actual_episodes,
                (SELECT COUNT(*) FROM operational_failures WHERE active=1) AS actual_active,
                (SELECT COUNT(*) FROM operational_failure_observations) AS actual_observations,
                (SELECT COUNT(*) FROM operational_failure_requests) AS actual_requests
               FROM operational_failure_projection p WHERE singleton=1"""
        ).fetchone()
        if any(
            row[left] != row[right]
            for left, right in (
                ("episode_count", "actual_episodes"),
                ("active_count", "actual_active"),
                ("observation_count", "actual_observations"),
                ("request_count", "actual_requests"),
            )
        ):
            raise OperationalStatusUnavailable("operational status projection is incomplete")

    def get(self, failure_id: str) -> OperationalFailure | None:
        identity(failure_id)
        row = self._connection.execute(
            "SELECT payload_json FROM operational_failures WHERE failure_id=%s",
            (failure_id,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def get_active(self, problem_key: str) -> OperationalFailure | None:
        identity(problem_key)
        row = self._connection.execute(
            "SELECT payload_json FROM operational_failures WHERE problem_key=%s AND active=1",
            (problem_key,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def latest(self, problem_key: str) -> OperationalFailure | None:
        identity(problem_key)
        row = self._connection.execute(
            "SELECT payload_json FROM operational_failures WHERE problem_key=%s "
            "ORDER BY event_sequence DESC LIMIT 1",
            (problem_key,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def observation_receipt(self, receipt_id: str) -> OperationalFailure | None:
        row = self._connection.execute(
            "SELECT payload_json FROM operational_failure_observations WHERE receipt_id=%s",
            (receipt_id,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def request(self, request_id: str) -> RecoveryRequest | None:
        row = self._connection.execute(
            "SELECT payload_json FROM operational_failure_requests WHERE request_id=%s",
            (request_id,),
        ).fetchone()
        try:
            return None if row is None else RecoveryRequest.from_payload(_json(row["payload_json"]))
        except (TypeError, ValueError, KeyError) as exc:
            raise OperationalStatusUnavailable(
                "operational recovery projection is invalid"
            ) from exc

    def active_count(self) -> int:
        return self._read_ready_projection()["active_count"]

    def projection_revision(self) -> int:
        return self._read_ready_projection()["event_sequence"]

    def list_active(self, *, limit: int = 50, after: str = "") -> tuple[OperationalFailure, ...]:
        self.require_ready()
        if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not str:
            raise ValueError("operational failure page is invalid")
        if after:
            identity(after)
        rows = self._connection.execute(
            "SELECT payload_json FROM operational_failures WHERE active=1 AND failure_id>%s "
            "ORDER BY failure_id LIMIT %s",
            (after, limit),
        ).fetchall()
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def history(self, failure_id: str, *, limit: int = 50, after: int = 0) -> tuple[Event, ...]:
        identity(failure_id)
        if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not int or after < 0:
            raise ValueError("operational failure history page is invalid")
        rows = self._connection.execute(
            "SELECT * FROM events WHERE source='kernel.operational_failures' "
            "AND (payload_json::jsonb->>'failure_id') COLLATE \"C\"=%s AND sequence>%s "
            "ORDER BY sequence LIMIT %s",
            (failure_id, after, limit),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)

    def list_active_for_scope(
        self, *, operation: str, scope_id: str, plugin_id: str, limit: int = 128
    ) -> tuple[OperationalFailure, ...]:
        """Capture a bounded owner scope; filter before limiting the active projection."""
        self.require_ready()
        for value in (operation, scope_id, plugin_id):
            identity(value)
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("operational failure page is invalid")
        rows = self._connection.execute(
            "SELECT payload_json FROM operational_failures WHERE active=1 "
            "AND (payload_json::jsonb->'observation'->>'operation') COLLATE \"C\"=%s "
            "AND (payload_json::jsonb->'observation'->>'scope_id') COLLATE \"C\"=%s "
            "AND (payload_json::jsonb->'observation'->>'plugin_id') COLLATE \"C\"=%s "
            "ORDER BY failure_id LIMIT %s",
            (operation, scope_id, plugin_id, limit),
        ).fetchall()
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def put(
        self,
        failure: OperationalFailure,
        *,
        event: Event,
        request: RecoveryRequest | None,
        receipt_id: str | None,
    ) -> None:
        self._transactions.require_writable(self._connection)
        previous = self.get(failure.failure_id)
        if failure != failure_from_event(event, previous):
            raise OperationalFailureConflict(
                "operational projection differs from its canonical fact"
            )
        expected_request = event.payload["request"]
        if (
            request
            != (
                None if expected_request is None else RecoveryRequest.from_payload(expected_request)
            )
            or receipt_id != event.payload["receipt_id"]
        ):
            raise OperationalFailureConflict("operational projection receipt differs")
        previous_request = None if request is None else self.request(request.request_id)
        payload = _encode(failure.payload())
        changed = self._connection.execute(
            """INSERT INTO operational_failures
                 (failure_id,problem_key,active,revision,event_sequence,payload_json)
               VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(failure_id) DO UPDATE SET
                 active=excluded.active,revision=excluded.revision,
                 event_sequence=excluded.event_sequence,payload_json=excluded.payload_json
               WHERE operational_failures.revision = excluded.revision - 1
                 AND operational_failures.problem_key = excluded.problem_key""",
            (
                failure.failure_id,
                failure.problem_key,
                int(failure.active),
                failure.revision,
                failure.event_sequence,
                payload,
            ),
        )
        if changed.rowcount != 1:
            raise OperationalFailureConflict("operational projection revision changed")
        if receipt_id is not None:
            self._connection.execute(
                "INSERT INTO operational_failure_observations VALUES (%s,%s,%s)",
                (receipt_id, event.sequence, payload),
            )
        if request is not None:
            self._connection.execute(
                """INSERT INTO operational_failure_requests VALUES (%s,%s,%s,%s)
                   ON CONFLICT(request_id) DO UPDATE SET
                       event_sequence=excluded.event_sequence,payload_json=excluded.payload_json""",
                (
                    request.request_id,
                    request.failure_id,
                    event.sequence,
                    _encode(request.payload()),
                ),
            )
        watermark = self._connection.execute(
            """UPDATE operational_failure_projection SET event_sequence=%s,
               episode_count=episode_count+%s, active_count=active_count+%s,
               observation_count=observation_count+%s, request_count=request_count+%s
               WHERE singleton=1""",
            (
                event.sequence,
                int(previous is None),
                int(failure.active) - (0 if previous is None else int(previous.active)),
                int(receipt_id is not None),
                int(request is not None and previous_request is None),
            ),
        )
        if watermark.rowcount != 1:
            raise OperationalStatusUnavailable("operational projection watermark is unavailable")

    def rebuild(self, events: tuple[Event, ...] | None = None) -> None:
        """Rebuild only from validated canonical facts inside one explicit transaction."""
        self._transactions.require_writable(self._connection)
        if events is None:
            rows = self._connection.execute(
                "SELECT * FROM events WHERE source='kernel.operational_failures' ORDER BY sequence",
            ).fetchall()
            events = tuple(event_from_row(row) for row in rows)
        self._connection.execute("DELETE FROM operational_failure_requests")
        self._connection.execute("DELETE FROM operational_failure_observations")
        self._connection.execute("DELETE FROM operational_failures")
        self._connection.execute("DELETE FROM operational_failure_projection")
        self._connection.execute("INSERT INTO operational_failure_projection(singleton) VALUES(1)")
        branes = PostgreSQLBraneStore(self._connection, self._transactions)
        relations = PostgreSQLRelationStore(self._connection, self._transactions)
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
