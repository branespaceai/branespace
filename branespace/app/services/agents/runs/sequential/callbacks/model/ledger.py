"""Concrete composition adapter for sequential model callback fact ports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialAgentModelFactLedgerAdapter:
    """Bind same-connection transaction, event, and relation participants."""

    __slots__ = ("_events", "_relation_store", "_relation_writer", "_transactions", "_phase")

    def __init__(
        self,
        *,
        transactions: object,
        events: object,
        relation_writer: object,
        relation_store: object,
        storage_phase=None,
    ) -> None:
        required = (
            (transactions, "require_active"),
            (events, "append"),
            (events, "get_event"),
            (events, "list_events_by_type"),
            (relation_writer, "create_relation_in_current_transaction"),
            (relation_store, "get_relation"),
            (relation_store, "list_relations_for_target_by_types"),
        )
        if any(not callable(getattr(owner, method, None)) for owner, method in required):
            raise TypeError("sequential model fact-ledger ports are unavailable.")
        self._transactions = transactions
        self._events = events
        self._relation_writer = relation_writer
        self._relation_store = relation_store
        self._phase = storage_phase
        if storage_phase is not None:
            self.require_phase(storage_phase)

    def require_phase(self, storage_phase):
        if storage_phase is not self._phase or storage_phase is None:
            raise ValueError("model fact ledger belongs to another storage phase.")
        storage_phase.require()
        session = storage_phase.session
        if (
            (self._transactions is not session and self._transactions is not session.transactions)
            or self._events is not session.events
            or self._relation_store is not session.relations
            or self._relation_writer is not session.brane_commands
        ):
            raise ValueError("model fact ledger participants differ from its storage phase.")

    def _require_live(self):
        if self._phase is not None:
            self.require_phase(self._phase)

    def require_active(self, scope: TransactionScope) -> None:
        self._require_live()
        self._transactions.require_active(scope)

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self._require_live()
        if self._phase is not None:
            return self._events.append_in_current_transaction(
                scope=self._phase.scope, event_type=event_type, actor_id=actor_id,
                source=source, payload=payload,
            )
        return self._events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )

    def get_event(self, event_id: str) -> Event | None:
        self._require_live()
        return self._events.get_event(event_id)

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        move_id: str | None = None,
        invocation_id: str | None = None,
        capability_name: str | None = None,
    ) -> tuple[Event, ...]:
        self._require_live()
        return self._events.list_events_by_type(
            event_types=event_types,
            limit=limit,
            move_id=move_id,
            invocation_id=invocation_id,
            capability_name=capability_name,
        )

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        self.require_active(scope)
        return self._relation_writer.create_relation_in_current_transaction(
            scope=scope,
            relation_type=relation_type,
            participants=participants,
            actor_id=actor_id,
            weight=weight,
            schema_version=schema_version,
        )

    def get_relation(self, relation_id: str) -> Relation | None:
        self._require_live()
        return self._relation_store.get_relation(relation_id)

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]:
        self._require_live()
        return self._relation_store.list_relations_for_target_by_types(
            target_type=target_type,
            target_id=target_id,
            relation_types=relation_types,
            limit=limit,
        )


__all__ = ["SequentialAgentModelFactLedgerAdapter"]
