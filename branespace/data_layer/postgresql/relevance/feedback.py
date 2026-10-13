"""Native contextual feedback facts; ranking remains provider-owned."""

from __future__ import annotations

import json

from branespace.data_layer.postgresql.substrate.graph import PostgreSQLBraneStore
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.feedback import (
    FEEDBACK_BRANE_TYPE,
    FEEDBACK_EVENT_SOURCE,
    FEEDBACK_SET_EVENT_TYPE,
    FeedbackAssessment,
    FeedbackCommand,
)


class PostgreSQLFeedbackStore:
    def __init__(self, connection, transactions) -> None:
        self._connection = connection
        self._transactions = transactions

    def get(self, assessment_id: str) -> FeedbackAssessment | None:
        row = self._connection.execute(
            "SELECT payload_json FROM feedback_assessments WHERE assessment_id = %s",
            (assessment_id,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def receipt(self, command_id: str) -> FeedbackAssessment | None:
        row = self._connection.execute(
            "SELECT payload_json FROM feedback_command_receipts WHERE command_id = %s",
            (command_id,),
        ).fetchone()
        return None if row is None else self._decode(row["payload_json"])

    def put(self, assessment: FeedbackAssessment) -> None:
        self._transactions.require_writable(self._connection)
        command = assessment.command
        payload = json.dumps(assessment.payload(), ensure_ascii=False, separators=(",", ":"))
        self._connection.execute(
            """INSERT INTO feedback_assessments
                (assessment_id, actor_id, context_authority_id, context_brane_id,
                 kind, revision, event_sequence, payload_json)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT(assessment_id) DO UPDATE SET
                 revision=excluded.revision, event_sequence=excluded.event_sequence,
                 payload_json=excluded.payload_json""",
            (
                assessment.assessment_id,
                command.actor_id,
                command.context.authority_id,
                command.context.brane_id,
                command.kind,
                assessment.revision,
                assessment.event_sequence,
                payload,
            ),
        )
        self._connection.execute(
            "INSERT INTO feedback_command_receipts VALUES (%s, %s, %s)",
            (command.command_id, assessment.event_sequence, payload),
        )

    def for_context(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> tuple[FeedbackAssessment, ...]:
        rows = self._connection.execute(
            """SELECT payload_json FROM feedback_assessments
               WHERE actor_id=%s AND context_authority_id=%s AND context_brane_id=%s AND kind=%s
               ORDER BY assessment_id""",
            (actor_id, authority_id, brane_id, kind),
        ).fetchall()
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def context_revision(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> int:
        return self._connection.execute(
            "SELECT COALESCE(MAX(event_sequence),0) AS revision FROM feedback_assessments "
            "WHERE actor_id=%s AND context_authority_id=%s AND context_brane_id=%s AND kind=%s",
            (actor_id, authority_id, brane_id, kind),
        ).fetchone()["revision"]

    def context_page(
        self,
        *,
        actor_id: str,
        authority_id: str,
        brane_id: str,
        kind: str,
        after: str = "",
        limit: int = 256,
    ) -> tuple[FeedbackAssessment, ...]:
        if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not str:
            raise ValueError("feedback page is invalid")
        rows = self._connection.execute(
            "SELECT payload_json FROM feedback_assessments "
            "WHERE actor_id=%s AND context_authority_id=%s AND context_brane_id=%s AND kind=%s "
            "AND assessment_id>%s ORDER BY assessment_id LIMIT %s",
            (actor_id, authority_id, brane_id, kind, after, limit),
        ).fetchall()
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def rebuild(self, events: tuple[Event, ...]) -> None:
        """Replay only canonical assessment facts within the caller's transaction."""
        self._transactions.require_writable(self._connection)
        self._connection.execute("DELETE FROM feedback_command_receipts")
        self._connection.execute("DELETE FROM feedback_assessments")
        for event in events:
            if event.source != FEEDBACK_EVENT_SOURCE or event.event_type != FEEDBACK_SET_EVENT_TYPE:
                continue
            payload = event.payload
            assessment = FeedbackAssessment(
                assessment_id=payload["assessment_id"],
                command=FeedbackCommand.from_payload(payload["command"]),
                revision=payload["revision"],
                event_id=event.id,
                event_sequence=event.sequence,
                updated_at=event.created_at,
            )
            current = self.get(assessment.assessment_id)
            if (
                payload.get("schema_version") != 1
                or assessment.command.expected_revision
                != (0 if current is None else current.revision)
                or assessment.command.actor_id != event.actor_id
            ):
                raise ValueError("feedback event history is inconsistent")
            branes = PostgreSQLBraneStore(self._connection, self._transactions)
            brane = branes.get_brane(assessment.assessment_id)
            if brane is None:
                branes.create_brane(
                    brane_id=assessment.assessment_id,
                    brane_type=FEEDBACK_BRANE_TYPE,
                    source_event_id=event.id,
                )
            elif brane.brane_type != FEEDBACK_BRANE_TYPE:
                raise ValueError("feedback identity belongs to a different brane type")
            self.put(assessment)

    @staticmethod
    def _decode(payload: str) -> FeedbackAssessment:
        return FeedbackAssessment.from_payload(json.loads(payload))
