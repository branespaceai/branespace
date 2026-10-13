"""Native contextual feedback facts; ranking remains provider-owned."""

import json

from branespace.data_layer.oracle.database.statements import execute as native_execute
from branespace.data_layer.oracle.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.feedback import (
    FEEDBACK_BRANE_TYPE,
    FEEDBACK_EVENT_SOURCE,
    FEEDBACK_SET_EVENT_TYPE,
    FeedbackAssessment,
    FeedbackCommand,
)


class OracleFeedbackStore:
    def __init__(self, connection, transactions) -> None:
        self._connection = connection
        self._transactions = transactions

    def get(self, assessment_id: str) -> FeedbackAssessment | None:
        row = native_row(
            self._connection,
            "SELECT payload_json FROM feedback_assessments WHERE assessment_id = :1",
            native_bindings((assessment_id,)),
        )
        return None if row is None else self._decode(row["payload_json"])

    def receipt(self, command_id: str) -> FeedbackAssessment | None:
        row = native_row(
            self._connection,
            "SELECT payload_json FROM feedback_command_receipts WHERE command_id = :1",
            native_bindings((command_id,)),
        )
        return None if row is None else self._decode(row["payload_json"])

    def put(self, assessment: FeedbackAssessment) -> None:
        self._transactions.require_writable(self._connection)
        command = assessment.command
        payload = json.dumps(assessment.payload(), ensure_ascii=False, separators=(",", ":"))
        with self._transactions.savepoint():
            changed = native_execute(
                self._connection,
                "UPDATE feedback_assessments SET revision=:revision, event_sequence=:sequence, "
                "payload_json=:payload WHERE assessment_id=:id",
                {
                    "revision": assessment.revision,
                    "sequence": assessment.event_sequence,
                    "payload": payload,
                    "id": assessment.assessment_id,
                },
            )
            if changed == 0:
                native_execute(
                    self._connection,
                    "INSERT INTO feedback_assessments "
                    "(assessment_id,actor_id,context_authority_id,context_brane_id,kind,revision,event_sequence,payload_json)"
                    " VALUES (:id,:actor,:authority,:brane,:kind,:revision,:sequence,:payload)",
                    {
                        "id": assessment.assessment_id,
                        "actor": command.actor_id,
                        "authority": command.context.authority_id,
                        "brane": command.context.brane_id,
                        "kind": command.kind,
                        "revision": assessment.revision,
                        "sequence": assessment.event_sequence,
                        "payload": payload,
                    },
                )
            elif changed != 1:
                raise ValueError("Feedback identity is ambiguous.")
            native_execute(
                self._connection,
                "INSERT INTO feedback_command_receipts (command_id,event_sequence,payload_json) VALUES "
                "(:id,:sequence,:payload)",
                {
                    "id": command.command_id,
                    "sequence": assessment.event_sequence,
                    "payload": payload,
                },
            )

    def for_context(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> tuple[FeedbackAssessment, ...]:
        rows = native_rows(
            self._connection,
            "SELECT payload_json FROM feedback_assessments WHERE actor_id=:1 AND context_authority_id=:2 "
            "AND context_brane_id=:3 AND kind=:4 ORDER BY assessment_id",
            native_bindings((actor_id, authority_id, brane_id, kind)),
        )
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def context_revision(
        self, *, actor_id: str, authority_id: str, brane_id: str, kind: str
    ) -> int:
        return native_row(
            self._connection,
            "SELECT COALESCE(MAX(event_sequence),0) AS revision FROM feedback_assessments WHERE actor_id=:1"
            " AND context_authority_id=:2 AND context_brane_id=:3 AND kind=:4",
            native_bindings((actor_id, authority_id, brane_id, kind)),
        )["revision"]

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
        rows = native_rows(
            self._connection,
            "SELECT payload_json FROM feedback_assessments WHERE actor_id=:1 AND context_authority_id=:2 "
            "AND context_brane_id=:3 AND kind=:4 AND (:5 IS NULL OR assessment_id>:5) ORDER BY "
            "assessment_id FETCH FIRST :6 ROWS ONLY",
            native_bindings((actor_id, authority_id, brane_id, kind, after, limit)),
        )
        return tuple(self._decode(row["payload_json"]) for row in rows)

    def rebuild(self, events: tuple[Event, ...]) -> None:
        """Replay only canonical assessment facts within the caller's transaction."""
        self._transactions.require_writable(self._connection)
        native_execute(self._connection, "DELETE FROM feedback_command_receipts")
        native_execute(self._connection, "DELETE FROM feedback_assessments")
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
            branes = OracleBraneStore(self._connection, self._transactions)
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
