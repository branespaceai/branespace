from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from threading import Lock
from typing import Any

from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

__all__: tuple[str, ...] = ()

_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON = (
    "Memory operation invocation fact unavailable."
)
_MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON = (
    "Memory operation invocation fact outcome is unknown."
)
_PROVEN_INTENT_TOKEN_SENTINEL = object()
_MEMORY_OPERATION_FACT_EVENT_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)


class _MemoryOperationInvocationFactUnavailable(RuntimeError):
    """Fixed private failure for a Memory invocation fact that is not proven."""


class _MemoryOperationFactInvariantError(RuntimeError):
    """Private transaction-body sentinel; never crosses this module boundary."""


class _ProvenMemoryOperationIntent:
    """One-shot private evidence of an exact, durably confirmed intent fact."""

    __slots__ = (
        "_app_home",
        "_consumed",
        "_guard",
        "_intent_event",
        "_lock",
        "_operation_id",
        "_parent_operation_id",
        "_participant",
        "_seal",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        operation_id: str,
        parent_operation_id: str,
        participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
        intent_event: Event,
    ) -> None:
        if _guard is not _PROVEN_INTENT_TOKEN_SENTINEL:
            raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)
        self._guard = _guard
        self._app_home = app_home
        self._operation_id = operation_id
        self._parent_operation_id = parent_operation_id
        self._participant = participant
        self._intent_event = intent_event
        self._lock = Lock()
        self._consumed = False
        self._seal = _intent_token_seal(self)

    def __repr__(self) -> str:
        return "<proven Memory operation intent>"

    def __copy__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: Any) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __reduce__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)


def _record_memory_operation_intent(
    *,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
) -> _ProvenMemoryOperationIntent:
    try:
        resolved_app_home = resolve_home(app_home)
        exact_participant = _require_exact_participant(participant)
        payload = memory_operation_intent_payload(
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            binding=exact_participant.binding,
            authority_scope=exact_participant.authority_scope,
            payload_persisted=False,
            response_data_persisted=False,
        )
        actor_id = exact_participant.binding.caller_plugin_id
    except Exception:
        raise _unavailable() from None

    written = _append_and_confirm(
        app_home=resolved_app_home,
        event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        actor_id=actor_id,
        payload=payload,
        before_append=lambda events: _require_operation_id_unused(
            events,
            operation_id=operation_id,
        ),
    )
    return _ProvenMemoryOperationIntent(
        _guard=_PROVEN_INTENT_TOKEN_SENTINEL,
        app_home=resolved_app_home,
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        participant=exact_participant,
        intent_event=written,
    )


def _record_memory_operation_outcome(
    *,
    intent: _ProvenMemoryOperationIntent,
    outcome_state: str,
    outcome_reason: str,
    recall_item_count: int | None,
    observe_disposition: str | None,
) -> Event:
    inspected = _inspect_intent(intent)
    participant = inspected._participant
    try:
        _require_exact_participant(participant)
        if outcome_state == "omitted" or outcome_reason == MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON:
            raise _MemoryOperationFactInvariantError
        payload = memory_operation_outcome_payload(
            operation_id=inspected._operation_id,
            parent_operation_id=inspected._parent_operation_id,
            binding=participant.binding,
            authority_scope=participant.authority_scope,
            outcome_state=outcome_state,
            outcome_reason=outcome_reason,
            recall_item_count=recall_item_count,
            observe_disposition=observe_disposition,
            payload_persisted=False,
            response_data_persisted=False,
        )
        actor_id = participant.binding.caller_plugin_id
    except Exception:
        raise _unavailable() from None

    claimed = _claim_intent(inspected)

    def require_intent(events: SQLiteEventStore) -> Event:
        try:
            readback = events.get_event(claimed._intent_event.id)
        except Exception as exc:
            raise _MemoryOperationFactInvariantError from exc
        _require_exact_event(
            readback,
            expected=claimed._intent_event,
            event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=actor_id,
            payload=claimed._intent_event.payload,
        )
        matching_intents, matching_outcomes = _facts_for_operation_id(
            events,
            operation_id=claimed._operation_id,
        )
        if matching_intents != (claimed._intent_event,) or matching_outcomes:
            raise _MemoryOperationFactInvariantError
        _require_matching_identity(
            intent_payload=claimed._intent_event.payload,
            outcome_payload=payload,
        )
        return claimed._intent_event

    return _append_and_confirm(
        app_home=claimed._app_home,
        event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        actor_id=actor_id,
        payload=payload,
        before_append=require_intent,
    )


def _record_memory_observe_persistence_denied_outcome(
    *,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryObserveParticipant,
) -> Event:
    try:
        resolved_app_home = resolve_home(app_home)
        exact_participant = _require_exact_observe_participant(participant)
        payload = memory_operation_outcome_payload(
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            binding=exact_participant.binding,
            authority_scope=exact_participant.authority_scope,
            outcome_state="omitted",
            outcome_reason=MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
            recall_item_count=None,
            observe_disposition=None,
            payload_persisted=False,
            response_data_persisted=False,
        )
        actor_id = exact_participant.binding.caller_plugin_id
    except Exception:
        raise _unavailable() from None

    return _append_and_confirm(
        app_home=resolved_app_home,
        event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        actor_id=actor_id,
        payload=payload,
        before_append=lambda events: _require_operation_id_unused(
            events,
            operation_id=operation_id,
        ),
    )


def _append_and_confirm(
    *,
    app_home: Path,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
    before_append: Callable[[SQLiteEventStore], Event | None],
) -> Event:
    commit_confirmed = False
    try:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                transactions.require_active(scope)
                preceding = before_append(events)
                written = events.append(
                    event_type=event_type,
                    actor_id=actor_id,
                    source=MEMORY_OPERATION_EVENT_SOURCE,
                    payload=payload,
                )
                _require_exact_event(
                    written,
                    expected=None,
                    event_type=event_type,
                    actor_id=actor_id,
                    payload=payload,
                )
                if type(preceding) is Event and written.sequence <= preceding.sequence:
                    raise _MemoryOperationFactInvariantError
            commit_confirmed = True
            try:
                readback = events.get_event(written.id)
            except Exception as exc:
                raise _outcome_unknown() from exc
            _require_exact_event(
                readback,
                expected=written,
                event_type=event_type,
                actor_id=actor_id,
                payload=payload,
            )
            return readback
    except TransactionOutcomeUnknownError:
        raise _outcome_unknown() from None
    except Exception:
        if commit_confirmed:
            raise _outcome_unknown() from None
        raise _unavailable() from None


def _claim_intent(intent: object) -> _ProvenMemoryOperationIntent:
    inspected = _inspect_intent(intent)
    try:
        with inspected._lock:
            if inspected._consumed is not False:
                raise _MemoryOperationFactInvariantError
            inspected._consumed = True
        return inspected
    except Exception:
        raise _unavailable() from None


def _inspect_intent(intent: object) -> _ProvenMemoryOperationIntent:
    if type(intent) is not _ProvenMemoryOperationIntent:
        raise _unavailable()
    try:
        lock = intent._lock
        if type(lock) is not type(Lock()):
            raise _MemoryOperationFactInvariantError
        with lock:
            if (
                intent._guard is not _PROVEN_INTENT_TOKEN_SENTINEL
                or intent._consumed is not False
                or intent._seal != _intent_token_seal(intent)
                or resolve_home(intent._app_home) != intent._app_home
            ):
                raise _MemoryOperationFactInvariantError
            participant = _require_exact_participant(intent._participant)
            payload = memory_operation_intent_payload(
                operation_id=intent._operation_id,
                parent_operation_id=intent._parent_operation_id,
                binding=participant.binding,
                authority_scope=participant.authority_scope,
                payload_persisted=False,
                response_data_persisted=False,
            )
            _require_exact_event(
                intent._intent_event,
                expected=None,
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=participant.binding.caller_plugin_id,
                payload=payload,
            )
        return intent
    except Exception:
        raise _unavailable() from None


def _require_exact_participant(
    participant: object,
) -> PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant:
    if type(participant) not in (
        PreparedMemoryObserveParticipant,
        PreparedMemoryRecallParticipant,
    ):
        raise _MemoryOperationFactInvariantError
    participant.__post_init__()
    return participant


def _require_exact_observe_participant(
    participant: object,
) -> PreparedMemoryObserveParticipant:
    if type(participant) is not PreparedMemoryObserveParticipant:
        raise _MemoryOperationFactInvariantError
    participant.__post_init__()
    return participant


def _intent_token_seal(intent: _ProvenMemoryOperationIntent) -> tuple[Any, ...]:
    return (
        intent._guard,
        intent._app_home,
        intent._operation_id,
        intent._parent_operation_id,
        id(intent._participant),
        intent._intent_event,
    )


def _require_operation_id_unused(
    events: SQLiteEventStore,
    *,
    operation_id: str,
) -> None:
    matching_intents, matching_outcomes = _facts_for_operation_id(
        events,
        operation_id=operation_id,
    )
    if matching_intents or matching_outcomes:
        raise _MemoryOperationFactInvariantError


def _facts_for_operation_id(
    events: SQLiteEventStore,
    *,
    operation_id: str,
) -> tuple[tuple[Event, ...], tuple[Event, ...]]:
    try:
        facts = events.list_events_by_type(event_types=_MEMORY_OPERATION_FACT_EVENT_TYPES)
    except Exception as exc:
        raise _MemoryOperationFactInvariantError from exc
    intents: list[Event] = []
    outcomes: list[Event] = []
    for fact in facts:
        try:
            if fact.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
                parsed = parse_memory_operation_intent_payload(fact.payload)
                target = intents
            elif fact.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
                parsed = parse_memory_operation_outcome_payload(fact.payload)
                target = outcomes
            else:
                raise _MemoryOperationFactInvariantError
        except Exception as exc:
            raise _MemoryOperationFactInvariantError from exc
        if parsed["operation_id"] == operation_id:
            target.append(fact)
    return tuple(intents), tuple(outcomes)


def _require_exact_event(
    event: object,
    *,
    expected: Event | None,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
) -> None:
    if (
        type(event) is not Event
        or (expected is not None and event != expected)
        or event.event_type != event_type
        or event.actor_id != actor_id
        or event.source != MEMORY_OPERATION_EVENT_SOURCE
        or event.payload != payload
    ):
        raise _MemoryOperationFactInvariantError
    try:
        if event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
            parsed = parse_memory_operation_intent_payload(event.payload)
        elif event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
            parsed = parse_memory_operation_outcome_payload(event.payload)
        else:
            raise _MemoryOperationFactInvariantError
    except Exception as exc:
        raise _MemoryOperationFactInvariantError from exc
    if parsed != payload:
        raise _MemoryOperationFactInvariantError


def _require_matching_identity(
    *,
    intent_payload: Mapping[str, Any],
    outcome_payload: Mapping[str, Any],
) -> None:
    try:
        if any(
            outcome_payload[field_name] != intent_payload[field_name]
            for field_name in MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS
        ):
            raise _MemoryOperationFactInvariantError
    except Exception as exc:
        raise _MemoryOperationFactInvariantError from exc


def _unavailable() -> _MemoryOperationInvocationFactUnavailable:
    return _MemoryOperationInvocationFactUnavailable(
        _MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON
    )


def _outcome_unknown() -> TransactionOutcomeUnknownError:
    return TransactionOutcomeUnknownError(_MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON)
