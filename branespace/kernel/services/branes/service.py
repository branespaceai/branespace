from __future__ import annotations

import uuid
from collections.abc import Sequence

from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_weight,
)
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class BraneRegistryService:
    def __init__(
        self,
        *,
        branes: BraneStore,
        relations: RelationStore,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._branes = branes
        self._relations = relations
        self._events = events
        self._transactions = transactions

    def create_brane(self, *, brane_type: str, actor_id: str | None) -> Brane:
        normalized_brane_type = require_non_empty("brane_type", brane_type)

        with self._transactions.transaction() as scope:
            return self.create_brane_in_current_transaction(
                scope=scope,
                brane_type=normalized_brane_type,
                actor_id=actor_id,
            )

    def create_brane_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        brane_type: str,
        actor_id: str | None,
    ) -> Brane:
        self._transactions.require_active(scope)
        normalized_brane_type = require_non_empty("brane_type", brane_type)
        brane_id = new_id()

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
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        normalized_weight = validate_relation_weight(weight)
        normalized_schema_version = validate_relation_schema_version(schema_version)

        with self._transactions.transaction() as scope:
            return self.create_relation_in_current_transaction(
                scope=scope,
                relation_type=normalized_relation_type,
                participants=normalized_participants,
                actor_id=actor_id,
                weight=normalized_weight,
                schema_version=normalized_schema_version,
            )

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        self._transactions.require_active(scope)
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        normalized_weight = validate_relation_weight(weight)
        normalized_schema_version = validate_relation_schema_version(schema_version)
        relation_id = new_id()

        for participant in normalized_participants:
            if (
                participant.target_type is RelationTargetType.BRANE
                and self._branes.get_brane(participant.target_id) is None
            ):
                raise BraneValidationError(f"brane not found: {participant.target_id}.")

        event = self._events.append(
            event_type=RELATION_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=RELATION_EVENT_SOURCE,
            payload={
                "relation_id": relation_id,
                "relation_type": normalized_relation_type,
                "weight": normalized_weight,
                "schema_version": normalized_schema_version,
                "participants": relation_participants_payload(normalized_participants),
            },
        )
        return self._relations.create_relation(
            relation_id=relation_id,
            relation_type=normalized_relation_type,
            participants=normalized_participants,
            source_event_id=event.id,
            weight=normalized_weight,
            schema_version=normalized_schema_version,
        )

    def get_relation(self, relation_id: str) -> Relation | None:
        return self._relations.get_relation(require_non_empty("relation_id", relation_id))


def new_id() -> str:
    return str(uuid.uuid4())
