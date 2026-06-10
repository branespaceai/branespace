from __future__ import annotations

import uuid
from collections.abc import Sequence

from branespace.kernel.domain.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    relation_participants_payload,
    require_non_empty,
    validate_relation_participants,
)
from branespace.kernel.ports.branes import BraneStore
from branespace.kernel.ports.events import EventAppender
from branespace.kernel.ports.relations import RelationStore
from branespace.kernel.ports.transactions import TransactionManager


class BraneRegistryService:
    def __init__(
        self,
        *,
        branes: BraneStore,
        relations: RelationStore,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._branes = branes
        self._relations = relations
        self._events = events
        self._transactions = transactions

    def create_brane(self, *, brane_type: str, actor_id: str | None) -> Brane:
        normalized_brane_type = require_non_empty("brane_type", brane_type)
        brane_id = new_id()

        with self._transactions.transaction():
            event = self._events.append(
                event_type=BRANE_CREATED_EVENT_TYPE,
                actor_id=actor_id,
                source=BRANE_EVENT_SOURCE,
                payload={"brane_id": brane_id, "brane_type": normalized_brane_type},
            )
            return self._branes.create_brane(
                brane_id=brane_id,
                brane_type=normalized_brane_type,
                source_event_id=event.id,
            )

    def get_brane(self, brane_id: str) -> Brane | None:
        return self._branes.get_brane(require_non_empty("brane_id", brane_id))

    def create_relation(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
    ) -> Relation:
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        relation_id = new_id()

        with self._transactions.transaction():
            for participant in normalized_participants:
                if self._branes.get_brane(participant.brane_id) is None:
                    raise BraneValidationError(f"brane not found: {participant.brane_id}.")

            event = self._events.append(
                event_type=RELATION_CREATED_EVENT_TYPE,
                actor_id=actor_id,
                source=RELATION_EVENT_SOURCE,
                payload={
                    "relation_id": relation_id,
                    "relation_type": normalized_relation_type,
                    "participants": relation_participants_payload(normalized_participants),
                },
            )
            return self._relations.create_relation(
                relation_id=relation_id,
                relation_type=normalized_relation_type,
                participants=normalized_participants,
                source_event_id=event.id,
            )

    def get_relation(self, relation_id: str) -> Relation | None:
        return self._relations.get_relation(require_non_empty("relation_id", relation_id))


def new_id() -> str:
    return str(uuid.uuid4())
