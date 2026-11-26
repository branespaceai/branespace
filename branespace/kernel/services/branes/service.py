from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from typing import Any

from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Brane,
    BraneValidationError,
    Relation,
    RelationDraft,
    RelationParticipant,
    relation_brane_target_ids,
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
        draft = RelationDraft(relation_type, tuple(participants), weight, schema_version)
        existing = existing_relation_brane_ids(self._branes, draft.participants)
        ((relation_id, fields),) = prepare_relation_creation_events(
            drafts=(draft,),
            existing_brane_ids=existing,
            actor_id=actor_id,
        )
        event = self._events.append(**fields)
        return self._relations.create_relation(
            relation_id=relation_id,
            relation_type=draft.relation_type,
            participants=draft.participants,
            source_event_id=event.id,
            weight=draft.weight,
            schema_version=draft.schema_version,
        )

    def get_relation(self, relation_id: str) -> Relation | None:
        return self._relations.get_relation(require_non_empty("relation_id", relation_id))


def new_id() -> str:
    return str(uuid.uuid4())


def existing_relation_brane_ids(branes, participants):
    endpoints = tuple(dict.fromkeys(relation_brane_target_ids(participants)))
    read = getattr(branes, "get_branes", None)
    values = (
        read(endpoints)
        if len(endpoints) > 1 and callable(read)
        else tuple(branes.get_brane(key) for key in endpoints)
    )
    if len(values) != len(endpoints) or any(
        brane is not None and brane.id != key for key, brane in zip(endpoints, values, strict=True)
    ):
        raise BraneValidationError("Relation endpoint evidence is inconsistent.")
    return {brane.id for brane in values if brane is not None}


def prepare_relation_creation_events(
    *,
    drafts: Sequence[RelationDraft],
    existing_brane_ids: Collection[str],
    actor_id: str | None,
) -> tuple[tuple[str, dict[str, Any]], ...]:
    """Canonical relation policy for single and batched persistence.

    Callers supply detached drafts and endpoint facts from their current writer.
    Validate the complete set before any event is appended; native projection
    batching changes neither endpoint rules nor the canonical event envelope.
    """
    for draft in drafts:
        for target_id in relation_brane_target_ids(draft.participants):
            if target_id not in existing_brane_ids:
                raise BraneValidationError(f"brane not found: {target_id}.")
    result = []
    for draft in drafts:
        identity = new_id()
        result.append(
            (
                identity,
                {
                    "event_type": RELATION_CREATED_EVENT_TYPE,
                    "actor_id": actor_id,
                    "source": RELATION_EVENT_SOURCE,
                    "payload": {
                        "relation_id": identity,
                        "relation_type": draft.relation_type,
                        "weight": draft.weight,
                        "schema_version": draft.schema_version,
                        "participants": relation_participants_payload(draft.participants),
                    },
                },
            )
        )
    return tuple(result)
