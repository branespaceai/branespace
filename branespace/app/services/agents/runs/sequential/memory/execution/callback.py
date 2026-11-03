from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from dataclasses import replace
from threading import RLock, get_ident
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.service import BraneRegistryService

from .callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from .callback_contracts import (
    _READY_STATES,
    _RECALL_UNAVAILABLE_REASON,
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
    SequentialBoundMemoryRecallOwner,
    SequentialMemoryRecallEffectResult,
    SequentialMemoryRecallFactLedger,
    SequentialMemoryRecallFailed,
    SequentialMemoryRecallIdentity,
    SequentialMemoryRecallIntentDraft,
    SequentialMemoryRecallItem,
    SequentialMemoryRecallMoveLifecycle,
    SequentialMemoryRecallResult,
    SequentialMemoryRecallSessionCustody,
    SequentialMemoryRecallUnavailable,
    SequentialMoveCallbackResult,
    _require_original_input,
)

__all__ = (
    "SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE",
    "SequentialADR121MemoryRecallOwner",
    "SequentialBoundMemoryRecallOwner",
    "SequentialMemoryRecallCallback",
    "SequentialMemoryRecallEffectResult",
    "SequentialMemoryRecallFactLedger",
    "SequentialMemoryRecallFactLedgerAdapter",
    "SequentialMemoryRecallFailed",
    "SequentialMemoryRecallFacts",
    "SequentialMemoryRecallIdentity",
    "SequentialMemoryRecallIntentDraft",
    "SequentialMemoryRecallItem",
    "SequentialMemoryRecallMoveLifecycle",
    "SequentialMemoryRecallResult",
    "SequentialMemoryRecallUnavailable",
)


class SequentialMemoryRecallFactLedgerAdapter:
    """Compose exact Memory facts from transaction, event, and relation ports."""

    __slots__ = ("_events", "_relation_store", "_relation_writer", "_transactions")

    def __init__(
        self,
        *,
        transactions: object,
        events: object,
        relation_writer: object,
        relation_store: object,
    ) -> None:
        required = (
            (transactions, "require_active"),
            (events, "append"),
            (events, "get_event"),
            (events, "list_events_by_type"),
            (relation_writer, "create_relation_in_current_transaction"),
            (relation_store, "get_relation"),
        )
        if any(not callable(getattr(owner, method, None)) for owner, method in required):
            raise TypeError("Memory Recall fact ledger ports are unavailable.")
        self._transactions = transactions
        self._events = events
        self._relation_writer = relation_writer
        self._relation_store = relation_store

    def append_intent_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        actor_id: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self._transactions.require_active(scope)
        operation_id = parse_memory_operation_intent_payload(payload)["operation_id"]
        intents, outcomes = self._operation_facts(operation_id)
        if intents or outcomes:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._events.append(
            event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=actor_id,
            source=MEMORY_OPERATION_EVENT_SOURCE,
            payload=payload,
        )

    def append_outcome_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        actor_id: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self._transactions.require_active(scope)
        parsed = parse_memory_operation_outcome_payload(payload)
        intents, outcomes = self._operation_facts(parsed["operation_id"])
        if (
            len(intents) != 1
            or outcomes
            or any(
                parsed[field_name] != intents[0].payload[field_name]
                for field_name in intents[0].payload
            )
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._events.append(
            event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            actor_id=actor_id,
            source=MEMORY_OPERATION_EVENT_SOURCE,
            payload=payload,
        )

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: tuple[RelationParticipant, ...],
        actor_id: str,
    ) -> Relation:
        self._transactions.require_active(scope)
        return self._relation_writer.create_relation_in_current_transaction(
            scope=scope,
            relation_type=relation_type,
            participants=participants,
            actor_id=actor_id,
        )

    def get_event(self, event_id: str) -> Event | None:
        return self._events.get_event(event_id)

    def get_relation(self, relation_id: str) -> Relation | None:
        return self._relation_store.get_relation(relation_id)

    def _operation_facts(self, operation_id: str) -> tuple[tuple[Event, ...], tuple[Event, ...]]:
        facts = self._events.list_events_by_type(
            event_types=(
                MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            ),
            operation_id=operation_id,
            limit=3,
        )
        intents: list[Event] = []
        outcomes: list[Event] = []
        for fact in facts:
            if fact.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
                parsed = parse_memory_operation_intent_payload(fact.payload)
                target = intents
            elif fact.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
                parsed = parse_memory_operation_outcome_payload(fact.payload)
                target = outcomes
            else:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            if parsed["operation_id"] != operation_id:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            target.append(fact)
        return tuple(intents), tuple(outcomes)


class SequentialMemoryRecallFacts:
    """Appends exact ADR-121 facts and relation within the JIT Move transactions."""

    __slots__ = (
        "_draft",
        "_identity",
        "_intent_event",
        "_ledger",
        "_lock",
        "_operation_id",
        "_owner",
        "_owner_thread_id",
        "_relation",
        "_terminal_event",
        "_storage",
    )

    def __init__(
        self,
        *,
        identity: SequentialMemoryRecallIdentity,
        owner: SequentialBoundMemoryRecallOwner,
        ledger: SequentialMemoryRecallFactLedger | None = None,
        storage: RunStorage | None = None,
    ) -> None:
        if type(identity) is not SequentialMemoryRecallIdentity:
            raise TypeError("identity must be a SequentialMemoryRecallIdentity.")
        if owner is None or (storage is None and ledger is None):
            raise TypeError("bound Recall facts require owner and ledger.")
        if storage is not None and (type(storage) is not RunStorage or ledger is not None):
            raise TypeError("bound Recall facts require one logical storage owner.")
        self._storage = storage
        self._identity = identity
        self._owner = owner
        self._ledger = ledger
        self._operation_id: str | None = None
        self._owner_thread_id = get_ident()
        self._draft: SequentialMemoryRecallIntentDraft | None = None
        self._intent_event: Event | None = None
        self._terminal_event: Event | None = None
        self._relation: Relation | None = None
        self._lock = RLock()

    def _phase_ledger(self, storage_phase, *, scope=None):
        if self._storage is None:
            if storage_phase is not None:
                raise ValueError("Legacy Memory facts cannot receive a Run storage phase.")
            return self._ledger
        if scope is None:
            self._storage.require_phase(storage_phase)
        else:
            self._storage.require_phase(storage_phase, scope=scope)
        session = storage_phase.session
        return SequentialMemoryRecallFactLedgerAdapter(
            transactions=session.transactions,
            events=session.events,
            relation_writer=BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            ),
            relation_store=session.relations,
        )

    @property
    def operation_id(self) -> str:
        if self._operation_id is None:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._operation_id

    def _bind_delegation_revision(
        self,
        revision: int,
    ) -> SequentialMemoryRecallIdentity:
        """Refresh the sole pre-T1 identity before this one-use callback."""

        self._require_thread()
        if type(revision) is not int or revision < 1:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        with self._lock:
            if self._draft is not None or self._intent_event is not None:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            identity = replace(
                self._identity,
                delegation_revision_at_admission=revision,
            )
            self._identity = identity
            return identity

    def append_memory_recall_intent_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
        storage_phase=None,
    ) -> SequentialMoveIntentEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        self._require_thread()
        _require_running_memory_move(move, self._identity, callback_ordinal)
        with self._lock:
            if self._draft is not None or self._intent_event is not None:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            draft = self._owner.prepare_intent(
                parent_operation_id=self._identity.invocation_id,
                **({} if storage_phase is None else {"storage_phase": storage_phase}),
            )
            self._require_intent_draft(draft)
            self._operation_id = draft.payload["operation_id"]
            event = ledger.append_intent_in_current_transaction(
                scope=scope,
                actor_id=draft.actor_id,
                payload=draft.payload,
            )
            _require_memory_event(
                event,
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=draft.actor_id,
                payload=draft.payload,
            )
            self._draft = draft
            self._intent_event = event
            return SequentialMoveIntentEvidence(
                role=SequentialMoveRole.MEMORY_RECALL,
                intent_event_id=event.id,
            )

    def require_memory_recall_intent_readback(
        self,
        *,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        self._require_thread()
        _require_running_memory_move(move, self._identity, evidence_move_ordinal=move.sequence)
        with self._lock:
            event, draft = self._required_intent()
            if (
                evidence.role is not SequentialMoveRole.MEMORY_RECALL
                or evidence.intent_event_id != event.id
                or evidence.supporting_event_ids
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            readback = ledger.get_event(event.id)
            _require_exact_event(readback, event)
            _require_memory_event(
                readback,
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=draft.actor_id,
                payload=draft.payload,
            )

    def append_memory_recall_terminal_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        storage_phase=None,
    ) -> SequentialMoveTerminalEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        self._require_thread()
        _require_running_memory_move(move, self._identity, evidence_move_ordinal=move.sequence)
        with self._lock:
            intent_event, draft = self._required_intent()
            if (
                intent.role is not SequentialMoveRole.MEMORY_RECALL
                or intent.intent_event_id != intent_event.id
                or self._terminal_event is not None
                or self._relation is not None
                or type(effect) is not SequentialMoveEffect
                or type(effect.value) is not SequentialMemoryRecallEffectResult
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            result = effect.value
            if (effect.terminal_state is MoveState.COMPLETED) != (result.state in _READY_STATES):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            self._require_effect_result(result, draft=draft)
            terminal_event: Event | None = None
            relation: Relation | None = None
            if result.outcome_payload is not None:
                terminal_event = ledger.append_outcome_in_current_transaction(
                    scope=scope,
                    actor_id=draft.actor_id,
                    payload=result.outcome_payload,
                )
                _require_memory_event(
                    terminal_event,
                    event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    actor_id=draft.actor_id,
                    payload=result.outcome_payload,
                )
            if effect.terminal_state is MoveState.COMPLETED:
                if terminal_event is None:
                    raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
                participants = _memory_relation_participants(
                    move_id=move.id,
                    intent_event_id=intent_event.id,
                    outcome_event_id=terminal_event.id,
                )
                relation = ledger.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
                    participants=participants,
                    actor_id=self._identity.agent_provider_plugin_id,
                )
                _require_memory_relation(relation, participants=participants)
            self._terminal_event = terminal_event
            self._relation = relation
            return SequentialMoveTerminalEvidence(
                role=SequentialMoveRole.MEMORY_RECALL,
                terminal_event_ids=(() if terminal_event is None else (terminal_event.id,)),
                relation_id=None if relation is None else relation.id,
            )

    def require_memory_recall_terminal_readback(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        self._require_thread()
        if (
            type(effect) is not SequentialMoveEffect
            or type(effect.value) is not SequentialMemoryRecallEffectResult
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        _require_terminal_memory_move(move, self._identity, effect=effect)
        with self._lock:
            intent_event, draft = self._required_intent()
            if (
                intent.intent_event_id != intent_event.id
                or terminal.role is not SequentialMoveRole.MEMORY_RECALL
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            result = effect.value
            terminal_event = self._terminal_event
            relation = self._relation
            expected_terminal_ids = () if terminal_event is None else (terminal_event.id,)
            if terminal.terminal_event_ids != expected_terminal_ids:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            if terminal_event is not None:
                readback_event = ledger.get_event(terminal_event.id)
                _require_exact_event(readback_event, terminal_event)
                assert result.outcome_payload is not None
                _require_memory_event(
                    readback_event,
                    event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    actor_id=draft.actor_id,
                    payload=result.outcome_payload,
                )
            if effect.terminal_state is MoveState.COMPLETED:
                if relation is None or terminal.relation_id != relation.id:
                    raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
                readback_relation = ledger.get_relation(relation.id)
                _require_exact_relation(readback_relation, relation)
                _require_memory_relation(
                    readback_relation,
                    participants=_memory_relation_participants(
                        move_id=move.id,
                        intent_event_id=intent_event.id,
                        outcome_event_id=terminal_event.id,
                    ),
                )
            elif relation is not None or terminal.relation_id is not None:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)

    def _required_intent(
        self,
    ) -> tuple[Event, SequentialMemoryRecallIntentDraft]:
        if self._intent_event is None or self._draft is None:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._intent_event, self._draft

    def _require_intent_draft(self, draft: object) -> None:
        if type(draft) is not SequentialMemoryRecallIntentDraft:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        payload = draft.payload
        if (
            draft.actor_id != self._identity.agent_provider_plugin_id
            or (self._operation_id is not None and payload["operation_id"] != self._operation_id)
            or payload["parent_operation_id"] != self._identity.invocation_id
            or payload["capability_name"] != MEMORY_RECALL_CAPABILITY_NAME
            or payload["provider_ordinal"] != 0
            or payload["provider_required"] is not True
            or payload["selected_provider_id"] != self._identity.memory_provider_id
            or payload["selected_provider_plugin_id"] != self._identity.memory_plugin_id
            or payload["binding_digest"] != self._identity.memory_binding_digest
            or payload["authority_scope_digest"] != self._identity.memory_authority_scope_digest
            or payload["payload_persisted"] is not False
            or payload["response_data_persisted"] is not False
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)

    def _require_effect_result(
        self,
        result: SequentialMemoryRecallEffectResult,
        *,
        draft: SequentialMemoryRecallIntentDraft,
    ) -> None:
        outcome = result.outcome_payload
        if outcome is not None:
            for field_name in draft.payload:
                if field_name in {"payload_persisted", "response_data_persisted"}:
                    continue
                if outcome[field_name] != draft.payload[field_name]:
                    raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            if (
                outcome["payload_persisted"] is not False
                or outcome["response_data_persisted"] is not False
                or outcome["observe_disposition"] is not None
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        if result.state in _READY_STATES:
            if (
                outcome is None
                or outcome["outcome_state"] != "success"
                or outcome["outcome_reason"] != MEMORY_RECALL_SUCCEEDED_REASON
                or outcome["recall_item_count"] != len(result.items)
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        elif outcome is not None and (
            outcome["outcome_state"] != "failed" or outcome["recall_item_count"] is not None
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


class SequentialMemoryRecallCallback:
    """Bound-only, thread-affine, exactly-once ADR-123 Recall callback."""

    __slots__ = (
        "_completed_move",
        "_consumed",
        "_effect_active",
        "_facts",
        "_identity",
        "_lifecycle",
        "_lock",
        "_memory_mode",
        "_original_input",
        "_owner",
        "_owner_thread_id",
        "_revalidate",
        "_session",
        "_terminal_move",
        "_worker_generation_id",
    )

    def __init__(
        self,
        *,
        memory_mode: str,
        identity: SequentialMemoryRecallIdentity | None,
        original_input: tuple[str, ...],
        owner: SequentialBoundMemoryRecallOwner | None,
        lifecycle: SequentialMemoryRecallMoveLifecycle | None,
        facts: SequentialMemoryRecallFacts | None,
        revalidate: Callable[[], str | None] | None,
        session: SequentialMemoryRecallSessionCustody | None,
        worker_generation_id: str | None,
    ) -> None:
        if memory_mode not in {"disabled", "bound"}:
            raise ValueError("memory_mode must be disabled or bound.")
        _require_original_input(original_input)
        if memory_mode == "disabled":
            if any(
                value is not None
                for value in (
                    identity,
                    owner,
                    lifecycle,
                    facts,
                    revalidate,
                    session,
                    worker_generation_id,
                )
            ):
                raise ValueError("disabled Memory cannot retain Recall coordination.")
        elif (
            type(identity) is not SequentialMemoryRecallIdentity
            or owner is None
            or lifecycle is None
            or type(facts) is not SequentialMemoryRecallFacts
            or not callable(revalidate)
            or not callable(getattr(session, "require_callback_delegation_revision", None))
            or type(worker_generation_id) is not str
            or not worker_generation_id
        ):
            raise ValueError("bound Memory requires exact Recall coordination.")
        self._memory_mode = memory_mode
        self._identity = identity
        self._original_input = original_input
        self._owner = owner
        self._lifecycle = lifecycle
        self._facts = facts
        self._revalidate = revalidate
        self._session = session
        self._worker_generation_id = worker_generation_id
        self._owner_thread_id = get_ident()
        self._completed_move: Move | None = None
        self._terminal_move: Move | None = None
        self._consumed = False
        self._effect_active = False
        self._lock = RLock()

    @property
    def completed_move(self) -> Move | None:
        if get_ident() != self._owner_thread_id:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._completed_move

    @property
    def terminal_move(self) -> Move | None:
        if get_ident() != self._owner_thread_id:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._terminal_move

    def revoke(self) -> None:
        """Idempotently freeze an uncalled callback and revoke transferred custody."""

        with self._lock:
            self._consumed = True
        self._revoke_owner_no_raise()

    def retire_for_host_freeze(self) -> None:
        """Retire an unused bound Recall only from the exact host freeze path."""

        with self._lock:
            consumed = self._consumed
            self._consumed = True
            if self._effect_active:
                return
            owner = self._owner
            self._owner = None
        if owner is None:
            return
        with suppress(BaseException):
            if consumed:
                owner.revoke()
            else:
                owner.retire_unused_for_host_freeze()

    def recall(self) -> SequentialMemoryRecallResult:
        self._claim_once()
        if self._memory_mode == "disabled":
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        owner, lifecycle, facts, revalidate, session = self._bound_parts()
        identity = self._identity
        worker_generation_id = self._worker_generation_id
        if identity is None or worker_generation_id is None:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        try:
            with (
                nullcontext(None) if facts._storage is None
                else facts._storage.read("memory.callback.delegation")
            ) as storage_phase:
                revision = session.require_callback_delegation_revision(
                    run_id=identity.run_id,
                    delegation_id=identity.delegation_id,
                    delegation_scope_digest=identity.delegation_scope_digest,
                    binding_digest=identity.binding_digest,
                    worker_generation_id=worker_generation_id,
                    **({} if storage_phase is None else {"storage_phase": storage_phase}),
                )
            identity = facts._bind_delegation_revision(revision)
            move_metadata = identity.move_metadata()
        except Exception:
            self._revoke_owner_no_raise()
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON) from None

        def execute_effect(
            *,
            move: Move,
            intent: SequentialMoveIntentEvidence,
        ) -> SequentialMoveEffect[SequentialMemoryRecallEffectResult]:
            try:
                result = owner.invoke_once(
                    original_input=self._original_input,
                    move_id=move.id,
                    intent_event_id=intent.intent_event_id,
                    revalidate=revalidate,
                )
                if type(result) is not SequentialMemoryRecallEffectResult:
                    raise ValueError
            except Exception as exc:
                raise SequentialMoveOutcomeUnknown(
                    "sequential agent Move outcome is unknown."
                ) from exc
            return SequentialMoveEffect(
                terminal_state=(
                    MoveState.COMPLETED if result.state in _READY_STATES else MoveState.FAILED
                ),
                value=result,
            )

        with self._lock:
            self._effect_active = True
        try:
            callback = lifecycle.invoke_memory_recall(
                move_metadata=move_metadata,
                facts=facts,
                execute_effect=execute_effect,
            )
        finally:
            with self._lock:
                self._effect_active = False
            self._revoke_owner_no_raise()
        if (
            type(callback) is not SequentialMoveCallbackResult
            or callback.role is not SequentialMoveRole.MEMORY_RECALL
            or callback.move.state not in {MoveState.COMPLETED, MoveState.FAILED}
            or type(callback.value) is not SequentialMemoryRecallEffectResult
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        result = callback.value
        self._terminal_move = callback.move
        if callback.fatal or result.state == "known_failure":
            raise SequentialMemoryRecallFailed(result.failure_reason or "protocol_invalid")
        self._completed_move = callback.move
        return SequentialMemoryRecallResult(state=result.state, items=result.items)

    def _claim_once(self) -> None:
        with self._lock:
            if self._consumed or get_ident() != self._owner_thread_id:
                self._consumed = True
                self._revoke_owner_no_raise()
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            self._consumed = True

    def _bound_parts(
        self,
    ) -> tuple[
        SequentialBoundMemoryRecallOwner,
        SequentialMemoryRecallMoveLifecycle,
        SequentialMemoryRecallFacts,
        Callable[[], str | None],
        SequentialMemoryRecallSessionCustody,
    ]:
        if (
            self._owner is None
            or self._lifecycle is None
            or type(self._facts) is not SequentialMemoryRecallFacts
            or self._revalidate is None
            or self._session is None
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return (
            self._owner,
            self._lifecycle,
            self._facts,
            self._revalidate,
            self._session,
        )

    def _revoke_owner_no_raise(self) -> None:
        with self._lock:
            owner = self._owner
            self._owner = None
        if owner is not None:
            with suppress(BaseException):
                owner.revoke()


def _memory_relation_participants(
    *,
    move_id: str,
    intent_event_id: str,
    outcome_event_id: str,
) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant(
            role="move",
            target_type=RelationTargetType.MOVE,
            target_id=move_id,
            position=1,
        ),
        RelationParticipant(
            role="memory_recall_intent_event",
            target_type=RelationTargetType.EVENT,
            target_id=intent_event_id,
            position=2,
        ),
        RelationParticipant(
            role="memory_recall_outcome_event",
            target_type=RelationTargetType.EVENT,
            target_id=outcome_event_id,
            position=3,
        ),
    )


def _require_running_memory_move(
    move: Move,
    identity: SequentialMemoryRecallIdentity,
    callback_ordinal: int | None = None,
    *,
    evidence_move_ordinal: int | None = None,
) -> None:
    ordinal = callback_ordinal if callback_ordinal is not None else evidence_move_ordinal
    if (
        type(move) is not Move
        or move.run_id != identity.run_id
        or move.move_type != SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        or move.state is not MoveState.RUNNING
        or type(ordinal) is not int
        or move.sequence != ordinal
    ):
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _require_terminal_memory_move(
    move: Move,
    identity: SequentialMemoryRecallIdentity,
    *,
    effect: SequentialMoveEffect[Any],
) -> None:
    if (
        type(move) is not Move
        or move.run_id != identity.run_id
        or move.move_type != SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        or move.state is not effect.terminal_state
    ):
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _require_memory_event(
    event: object,
    *,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
) -> None:
    if (
        type(event) is not Event
        or event.event_type != event_type
        or event.source != MEMORY_OPERATION_EVENT_SOURCE
        or event.actor_id != actor_id
        or event.payload != payload
    ):
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _require_exact_event(actual: Event | None, expected: Event) -> None:
    if type(actual) is not Event or actual != expected:
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _require_memory_relation(
    relation: object,
    *,
    participants: tuple[RelationParticipant, ...],
) -> None:
    if (
        type(relation) is not Relation
        or relation.relation_type != SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE
        or relation.schema_version != 1
        or relation.participants != participants
    ):
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _require_exact_relation(actual: Relation | None, expected: Relation) -> None:
    if type(actual) is not Relation or actual != expected:
        raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
