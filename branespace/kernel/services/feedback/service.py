"""Atomic assessment lifecycle; contains no relevance or scoring policy."""

from dataclasses import dataclass

from branespace.kernel.domain.substrate.feedback import (
    FEEDBACK_BRANE_TYPE,
    FEEDBACK_EVENT_SOURCE,
    FEEDBACK_SET_EVENT_TYPE,
    FeedbackAssessment,
    FeedbackCommand,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.feedback import FeedbackStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class FeedbackConflict(ValueError):
    """The command was reused or its observed assessment is stale."""


@dataclass
class FeedbackService:
    store: FeedbackStore
    events: EventAppender
    branes: BraneStore
    transactions: ScopedTransactionManager

    def record(self, command: FeedbackCommand, *, scope: TransactionScope) -> FeedbackAssessment:
        self.transactions.require_active(scope)
        previous = self.store.receipt(command.command_id)
        if previous is not None:
            if previous.command != command:
                raise FeedbackConflict("feedback command was used for a different assessment")
            return previous
        current = self.store.get(command.assessment_id)
        revision = 0 if current is None else current.revision
        if command.expected_revision != revision:
            raise FeedbackConflict("feedback changed; refresh its current assessment")
        event = self.events.append(
            event_type=FEEDBACK_SET_EVENT_TYPE,
            actor_id=command.actor_id,
            source=FEEDBACK_EVENT_SOURCE,
            payload={
                "schema_version": 1,
                "assessment_id": command.assessment_id,
                "revision": revision + 1,
                "command": command.payload(),
            },
        )
        if current is None:
            self.branes.create_brane(
                brane_id=command.assessment_id,
                brane_type=FEEDBACK_BRANE_TYPE,
                source_event_id=event.id,
            )
        assessment = FeedbackAssessment(
            assessment_id=command.assessment_id,
            command=command,
            revision=revision + 1,
            event_id=event.id,
            event_sequence=event.sequence,
            updated_at=event.created_at,
        )
        self.store.put(assessment)
        return assessment
