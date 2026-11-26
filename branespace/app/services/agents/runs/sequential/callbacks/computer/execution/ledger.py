"""Concrete same-connection ledger adapter for sequential computer facts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialComputerFactLedgerAdapter:
    """Bind the transaction, event, relation-writer, and relation-read ports."""

    __slots__ = ("_events", "_relation_store", "_relation_writer", "_transactions", "_phase")

    def __init__(
        self,
        *,
        storage_phase: RunStoragePhase,
    ) -> None:
        if type(storage_phase) is not RunStoragePhase:
            raise TypeError("Computer fact ledger requires an active Run storage phase.")
        session = storage_phase.session
        self._transactions = session.transactions
        self._events = session.events
        self._relation_writer = session.brane_commands
        self._relation_store = session.relations
        self._phase = storage_phase
        self._require_live()

    def _require_live(self):
        self._phase.require()
        session = self._phase.session
        if (
            self._transactions is not session.transactions
            or self._events is not session.events
            or self._relation_writer is not session.brane_commands
            or self._relation_store is not session.relations
        ):
            raise ValueError("computer fact ledger participants differ from its storage phase.")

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
        return self._events.append_in_current_transaction(
            scope=self._phase.scope,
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
        move_id: str | None = None,
        operation_id: str | None = None,
    ) -> tuple[Event, ...]:
        self._require_live()
        return self._events.list_events_by_type(
            event_types=event_types,
            move_id=move_id,
            operation_id=operation_id,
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


__all__ = ["SequentialComputerFactLedgerAdapter"]
