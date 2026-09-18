from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService


class BraneRegistryServiceTests(unittest.TestCase):
    def test_create_brane_appends_event_and_persists_projection_in_one_transaction(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )

        brane = service.create_brane(brane_type="core.message", actor_id="user")

        self.assertTrue(brane.id)
        self.assertEqual(brane.brane_type, "core.message")
        self.assertEqual(brane.source_event_id, "event-1")
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(events.appended[0]["event_type"], "kernel.brane.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {"brane_id": brane.id, "brane_type": "core.message"},
        )

    def test_create_relation_requires_existing_branes(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        brane = service.create_brane(brane_type="core.message", actor_id=None)
        events.appended.clear()
        transactions.calls.clear()

        with self.assertRaises(BraneValidationError):
            service.create_relation(
                relation_type="derived_from",
                participants=(
                    RelationParticipant(
                        role="source",
                        target_type=RelationTargetType.BRANE,
                        target_id=brane.id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="derived",
                        target_type=RelationTargetType.BRANE,
                        target_id="missing",
                        position=2,
                    ),
                ),
                actor_id="system",
            )

        self.assertEqual(events.appended, [])
        self.assertEqual(transactions.calls, ["begin", "rollback"])

    def test_create_relation_requires_contiguous_ordered_participant_positions(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        source = service.create_brane(brane_type="core.message", actor_id=None)
        derived = service.create_brane(brane_type="core.memory", actor_id=None)

        with self.assertRaises(BraneValidationError):
            service.create_relation(
                relation_type="derived_from",
                participants=(
                    RelationParticipant(
                        role="derived",
                        target_type=RelationTargetType.BRANE,
                        target_id=derived.id,
                        position=2,
                    ),
                    RelationParticipant(
                        role="source",
                        target_type=RelationTargetType.BRANE,
                        target_id=source.id,
                        position=1,
                    ),
                ),
                actor_id=None,
            )

    def test_create_relation_rejects_non_participant_items_before_transaction(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaises(BraneValidationError):
            service.create_relation(
                relation_type="derived_from",
                participants=("source", "derived"),  # type: ignore[arg-type]
                actor_id=None,
            )

        self.assertEqual(events.appended, [])
        self.assertEqual(transactions.calls, [])

    def test_create_relation_appends_event_and_preserves_contract_metadata(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        source = service.create_brane(brane_type="core.message", actor_id=None)
        derived = service.create_brane(brane_type="core.memory", actor_id=None)
        events.appended.clear()

        relation = service.create_relation(
            relation_type="derived_from",
            participants=(
                RelationParticipant(
                    role="source",
                    target_type=RelationTargetType.BRANE,
                    target_id=source.id,
                    position=1,
                ),
                RelationParticipant(
                    role="derived",
                    target_type=RelationTargetType.BRANE,
                    target_id=derived.id,
                    position=2,
                ),
            ),
            actor_id="system",
            weight=0.75,
            schema_version=2,
        )

        self.assertTrue(relation.id)
        self.assertEqual(relation.weight, 0.75)
        self.assertEqual(relation.schema_version, 2)
        self.assertEqual(
            relation.participants,
            (
                RelationParticipant(
                    role="source",
                    target_type=RelationTargetType.BRANE,
                    target_id=source.id,
                    position=1,
                ),
                RelationParticipant(
                    role="derived",
                    target_type=RelationTargetType.BRANE,
                    target_id=derived.id,
                    position=2,
                ),
            ),
        )
        self.assertEqual(events.appended[0]["event_type"], "kernel.relation.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "relation_id": relation.id,
                "relation_type": "derived_from",
                "weight": 0.75,
                "schema_version": 2,
                "participants": [
                    {
                        "role": "source",
                        "target_type": "brane",
                        "target_id": source.id,
                        "position": 1,
                    },
                    {
                        "role": "derived",
                        "target_type": "brane",
                        "target_id": derived.id,
                        "position": 2,
                    },
                ],
            },
        )

    def test_create_brane_in_current_transaction_does_not_start_nested_transaction(
        self,
    ) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )

        with transactions.transaction() as scope:
            brane = service.create_brane_in_current_transaction(
                scope=scope,
                brane_type="core.conversation",
                actor_id="user",
            )

        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(brane.brane_type, "core.conversation")
        self.assertEqual(store.branes[brane.id], brane)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.brane.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {"brane_id": brane.id, "brane_type": "core.conversation"},
        )

    def test_create_relation_in_current_transaction_does_not_start_nested_transaction(
        self,
    ) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        conversation = service.create_brane(brane_type="core.conversation", actor_id=None)
        message = service.create_brane(brane_type="core.message", actor_id=None)
        events.appended.clear()
        transactions.calls.clear()

        with transactions.transaction() as scope:
            relation = service.create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.conversation.has_message",
                participants=(
                    RelationParticipant(
                        role="conversation",
                        target_type=RelationTargetType.BRANE,
                        target_id=conversation.id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message.id,
                        position=2,
                    ),
                ),
                actor_id="user",
            )

        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(relation.relation_type, "core.conversation.has_message")
        self.assertEqual(store.relations[relation.id], relation)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.relation.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "relation_id": relation.id,
                "relation_type": "core.conversation.has_message",
                "weight": 1.0,
                "schema_version": 1,
                "participants": [
                    {
                        "role": "conversation",
                        "target_type": "brane",
                        "target_id": conversation.id,
                        "position": 1,
                    },
                    {
                        "role": "message",
                        "target_type": "brane",
                        "target_id": message.id,
                        "position": 2,
                    },
                ],
            },
        )

    def test_create_relation_validates_only_brane_targets_against_brane_store(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        source = service.create_brane(brane_type="core.message", actor_id=None)

        relation = service.create_relation(
            relation_type="derived_from",
            participants=(
                RelationParticipant(
                    role="source",
                    target_type=RelationTargetType.BRANE,
                    target_id=source.id,
                    position=1,
                ),
                RelationParticipant(
                    role="cause",
                    target_type=RelationTargetType.EVENT,
                    target_id="event-external",
                    position=2,
                ),
            ),
            actor_id="system",
        )

        self.assertEqual(relation.participants[1].target_type, RelationTargetType.EVENT)
        self.assertEqual(transactions.calls[-1], "commit")

    def test_all_current_transaction_methods_require_active_scope(self) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaises(TransactionScopeError):
            service.create_brane_in_current_transaction(
                scope=None,
                brane_type="core.message",
                actor_id=None,
            )
        with self.assertRaises(TransactionScopeError):
            service.create_relation_in_current_transaction(
                scope=None,
                relation_type="core.related",
                participants=(),
                actor_id=None,
            )

        self.assertEqual(store.branes, {})
        self.assertEqual(store.relations, {})
        self.assertEqual(events.appended, [])


class FakeBraneRegistry:
    def __init__(self) -> None:
        self.branes: dict[str, Brane] = {}
        self.relations: dict[str, Relation] = {}

    def create_brane(
        self,
        *,
        brane_id: str,
        brane_type: str,
        source_event_id: str,
    ) -> Brane:
        brane = Brane(
            id=brane_id,
            brane_type=brane_type,
            source_event_id=source_event_id,
            created_at="2026-06-10T00:00:00.000Z",
        )
        self.branes[brane.id] = brane
        return brane

    def get_brane(self, brane_id: str) -> Brane | None:
        return self.branes.get(brane_id)

    def create_relation(
        self,
        *,
        relation_id: str,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        source_event_id: str,
        weight: float,
        schema_version: int,
    ) -> Relation:
        relation = Relation(
            id=relation_id,
            relation_type=relation_type,
            participants=tuple(participants),
            source_event_id=source_event_id,
            created_at="2026-06-10T00:00:00.000Z",
            weight=weight,
            schema_version=schema_version,
        )
        self.relations[relation.id] = relation
        return relation

    def get_relation(self, relation_id: str) -> Relation | None:
        return self.relations.get(relation_id)


class FakeEventAppender:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self.appended.append(
            {
                "event_type": event_type,
                "actor_id": actor_id,
                "source": source,
                "payload": dict(payload),
            }
        )
        return Event(
            sequence=len(self.appended),
            id=f"event-{len(self.appended)}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=dict(payload),
            created_at="2026-06-10T00:00:00.000Z",
        )


class FakeTransactionManager:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self._active_scopes: set[TransactionScope] = set()

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        scope = TransactionScope()
        self.calls.append("begin")
        self._active_scopes.add(scope)
        try:
            yield scope
        except Exception:
            self.calls.append("rollback")
            raise
        else:
            self.calls.append("commit")
        finally:
            self._active_scopes.discard(scope)

    def require_active(self, scope: TransactionScope | None) -> None:
        if scope is None or scope not in self._active_scopes:
            raise TransactionScopeError("active transaction scope required")


if __name__ == "__main__":
    unittest.main()
