from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from threading import Lock
from typing import Any

from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
    _PreparedMemoryParticipantSnapshot,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.bootstrap.home.paths import resolve_home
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
from branespace.kernel.ports.agents.conversation_storage import ConversationEventStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

__all__: tuple[str, ...] = ()

_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON = (
    "Memory operation invocation fact unavailable."
)
_MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON = (
    "Memory operation invocation fact outcome is unknown."
)
_PROVEN_INTENT_TOKEN_SENTINEL = object()
_PREPARED_INTENT_DRAFT_SENTINEL = object()
_INTENT_PAYLOAD_SENTINEL = object()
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
        "_outcome_payload",
        "_outcome_taken",
        "_parent_operation_id",
        "_participant",
        "_participant_snapshot",
        "_caller_owned_outcome",
        "_seal",
        "_storage_provider",
        "_storage_history",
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
        caller_owned_outcome: bool = False,
        participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
    ) -> None:
        if _guard is not _PROVEN_INTENT_TOKEN_SENTINEL:
            raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)
        self._guard = _guard
        self._app_home = app_home
        self._operation_id = operation_id
        self._parent_operation_id = parent_operation_id
        self._participant = participant
        self._participant_snapshot = participant_snapshot
        self._intent_event = intent_event
        self._caller_owned_outcome = caller_owned_outcome
        self._outcome_payload: Mapping[str, Any] | None = None
        self._outcome_taken = False
        self._lock = Lock()
        self._consumed = False
        self._storage_provider = self._storage_history = None
        self._seal = _intent_token_seal(self)

    def __repr__(self) -> str:
        return "<proven Memory operation intent>"

    def __copy__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: Any) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __reduce__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)


class _MemoryOperationIntentPayload:
    """Nominal exact wrapper for validated, content-free intent metadata."""

    __slots__ = ("__payload",)

    def __init__(self, *, _guard: object, _payload: Mapping[str, Any]) -> None:
        if _guard is not _INTENT_PAYLOAD_SENTINEL:
            raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)
        self.__payload = parse_memory_operation_intent_payload(_payload)

    def _snapshot(self) -> Mapping[str, Any]:
        return parse_memory_operation_intent_payload(self.__payload)


class _PreparedMemoryOperationIntentDraft:
    """One-shot exact intent metadata awaiting a caller-owned durable append."""

    __slots__ = (
        "_app_home",
        "_claimed",
        "_guard",
        "_lock",
        "_operation_id",
        "_parent_operation_id",
        "_participant",
        "_participant_snapshot",
        "_payload",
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
        intent_payload: _MemoryOperationIntentPayload,
        participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
    ) -> None:
        if (
            _guard is not _PREPARED_INTENT_DRAFT_SENTINEL
            or type(intent_payload) is not _MemoryOperationIntentPayload
        ):
            raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)
        self._guard = _guard
        self._app_home = app_home
        self._operation_id = operation_id
        self._parent_operation_id = parent_operation_id
        self._participant = participant
        self._participant_snapshot = participant_snapshot
        self._payload = intent_payload._snapshot()
        self._lock = Lock()
        self._claimed = False
        self._seal = _intent_draft_seal(self)

    def __repr__(self) -> str:
        return "<prepared Memory operation intent draft>"

    def __copy__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: Any) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)

    def __reduce__(self) -> Any:
        raise TypeError(_MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON)


def _prepare_memory_operation_intent_draft(
    *,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
) -> _PreparedMemoryOperationIntentDraft:
    """Build exact content-free intent metadata without opening a transaction."""

    try:
        resolved_app_home = resolve_home(app_home)
        exact_participant = _participant_metadata(participant, participant_snapshot)
        intent_payload = _MemoryOperationIntentPayload(
            _guard=_INTENT_PAYLOAD_SENTINEL,
            _payload=memory_operation_intent_payload(
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                binding=exact_participant.binding,
                authority_scope=exact_participant.authority_scope,
                payload_persisted=False,
                response_data_persisted=False,
            ),
        )
    except Exception:
        raise _unavailable() from None
    return _PreparedMemoryOperationIntentDraft(
        _guard=_PREPARED_INTENT_DRAFT_SENTINEL,
        app_home=resolved_app_home,
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        participant=participant,
        participant_snapshot=participant_snapshot,
        intent_payload=intent_payload,
    )


def _memory_operation_intent_draft_values(
    draft: object,
) -> tuple[str, Mapping[str, Any]]:
    inspected = _inspect_intent_draft(draft)
    participant = _participant_metadata(inspected._participant, inspected._participant_snapshot)
    return participant.binding.caller_plugin_id, inspected._payload


def _prove_memory_operation_intent_draft(
    *,
    draft: object,
    intent_event: Event,
    storage_provider=None,
    storage_history=None,
) -> _ProvenMemoryOperationIntent:
    """Bind the caller's committed event to exact ADR-121 settlement custody.

    The caller owns outcome persistence and current destination disclosure.
    Returned Recall data is an internal handoff, never release authority.
    """

    inspected = _claim_intent_draft(draft)
    participant = _participant_metadata(inspected._participant, inspected._participant_snapshot)
    try:
        _require_exact_event(
            intent_event,
            expected=None,
            event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=participant.binding.caller_plugin_id,
            payload=inspected._payload,
        )
    except Exception:
        raise _unavailable() from None
    proven = _ProvenMemoryOperationIntent(
        _guard=_PROVEN_INTENT_TOKEN_SENTINEL,
        app_home=inspected._app_home,
        operation_id=inspected._operation_id,
        parent_operation_id=inspected._parent_operation_id,
        participant=inspected._participant,
        participant_snapshot=inspected._participant_snapshot,
        intent_event=intent_event,
        caller_owned_outcome=True,
    )
    if (storage_provider is None) != (storage_history is None):
        raise _unavailable()
    proven._storage_provider, proven._storage_history = storage_provider, storage_history
    proven._seal = _intent_token_seal(proven)
    return proven


def _take_memory_operation_outcome_draft(
    intent: object,
) -> Mapping[str, Any] | None:
    """Take the exact terminal metadata produced by one externally-factored effect."""

    if type(intent) is not _ProvenMemoryOperationIntent:
        raise _unavailable()
    try:
        with intent._lock:
            if (
                intent._guard is not _PROVEN_INTENT_TOKEN_SENTINEL
                or intent._seal != _intent_token_seal(intent)
                or intent._caller_owned_outcome is not True
                or intent._outcome_taken is not False
            ):
                raise _MemoryOperationFactInvariantError
            intent._outcome_taken = True
            if intent._consumed is False:
                return None
            payload = intent._outcome_payload
            if payload is None:
                raise _MemoryOperationFactInvariantError
            return parse_memory_operation_outcome_payload(payload)
    except Exception:
        raise _unavailable() from None


def _require_caller_owned_memory_operation_intent(
    *,
    intent: object,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
) -> _ProvenMemoryOperationIntent:
    """Revalidate one externally factored intent before its semantic effect."""

    inspected = _inspect_intent(intent)
    try:
        _participant_metadata(participant, participant_snapshot)
        if (
            inspected._caller_owned_outcome is not True
            or inspected._app_home != resolve_home(app_home)
            or inspected._operation_id != operation_id
            or inspected._parent_operation_id != parent_operation_id
            or inspected._participant is not participant
            or inspected._participant_snapshot is not participant_snapshot
        ):
            raise _MemoryOperationFactInvariantError
        return inspected
    except Exception:
        raise _unavailable() from None


def _record_memory_operation_intent(
    *,
    app_home: Path,
    operation_id: str,
    parent_operation_id: str,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
    runtime_snapshot=None,
) -> _ProvenMemoryOperationIntent:
    draft = _prepare_memory_operation_intent_draft(
        app_home=app_home,
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        participant=participant,
        participant_snapshot=participant_snapshot,
    )
    actor_id, payload = _memory_operation_intent_draft_values(draft)
    provider, history = _capture_event_storage(draft._app_home, runtime_snapshot)

    written = _append_and_confirm(
        app_home=draft._app_home,
        storage_provider=provider,
        expected_history=history,
        event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        actor_id=actor_id,
        payload=payload,
        before_append=lambda events: _require_operation_id_unused(
            events,
            operation_id=operation_id,
        ),
    )
    proven = _prove_memory_operation_intent_draft(draft=draft, intent_event=written)
    proven._caller_owned_outcome = False
    proven._storage_provider, proven._storage_history = provider, history
    proven._seal = _intent_token_seal(proven)
    return proven


def _record_memory_operation_outcome(
    *,
    intent: _ProvenMemoryOperationIntent,
    outcome_state: str,
    outcome_reason: str,
    recall_item_count: int | None,
    observe_disposition: str | None,
) -> Event | None:
    inspected = _inspect_intent(intent)
    participant = _participant_metadata(inspected._participant, inspected._participant_snapshot)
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

    if claimed._caller_owned_outcome:
        with claimed._lock:
            if claimed._outcome_payload is not None:
                raise _unavailable()
            claimed._outcome_payload = parse_memory_operation_outcome_payload(payload)
        return None

    def require_intent(events: ConversationEventStore) -> Event:
        matching_intents, matching_outcomes = _facts_for_operation_id(
            events,
            operation_id=claimed._operation_id,
        )
        if matching_intents != (claimed._intent_event,) or matching_outcomes:
            raise _MemoryOperationFactInvariantError
        _require_exact_event(
            matching_intents[0],
            expected=claimed._intent_event,
            event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=actor_id,
            payload=claimed._intent_event.payload,
        )
        _require_matching_identity(
            intent_payload=claimed._intent_event.payload,
            outcome_payload=payload,
        )
        return claimed._intent_event

    return _append_and_confirm(
        app_home=claimed._app_home,
        storage_provider=claimed._storage_provider,
        expected_history=claimed._storage_history,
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
    participant_snapshot: _PreparedMemoryParticipantSnapshot | None = None,
    runtime_snapshot=None,
) -> Event:
    try:
        resolved_app_home = resolve_home(app_home)
        exact_participant = _require_exact_observe_participant(
            _participant_metadata(participant, participant_snapshot)
        )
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

    provider, history = _capture_event_storage(resolved_app_home, runtime_snapshot)
    return _append_and_confirm(
        app_home=resolved_app_home,
        storage_provider=provider,
        expected_history=history,
        event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        actor_id=actor_id,
        payload=payload,
        before_append=lambda events: _require_operation_id_unused(
            events,
            operation_id=operation_id,
        ),
    )


def _capture_event_storage(app_home, runtime_snapshot):
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

    publication = None if runtime_snapshot is None else runtime_snapshot._publication_metadata
    if (
        publication is None
        or publication.home != app_home
        or publication.storage_provider is None
        or type(publication.history) is not CoreHistoryAdmission
    ):
        raise _unavailable()
    # These values are expectations, not a fresh authority result. Both callers
    # immediately enter the audit writer, which proves this exact pin before
    # any append and retains native exclusion through commit.
    return publication.storage_provider, publication.history


def _append_and_confirm(
    *,
    app_home: Path,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
    before_append: Callable[[ConversationEventStore], Event | None],
    storage_provider=None,
    expected_history=None,
) -> Event:
    commit_confirmed = False
    try:
        if storage_provider is None or expected_history is None:
            raise _unavailable()
        with storage_provider.phase_session(expected_history=expected_history) as owner:
            with owner.transaction() as (session, scope):
                if session.require_observed_history(expected_history) != expected_history:
                    raise _MemoryOperationFactInvariantError
                events = session.events
                checkpoint = session.transactions.phase_checkpoint(scope)
                preceding = before_append(events)
                session.transactions.require_phase_unchanged(scope, checkpoint)
                readback = _append_memory_fact_in_transaction(
                    session,
                    scope,
                    event_type=event_type,
                    actor_id=actor_id,
                    payload=payload,
                    preceding=preceding,
                )
            # A failed physical release after acknowledged commit cannot turn
            # the durable intent/outcome into an aborted or retryable command.
            commit_confirmed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise _outcome_unknown()
        return readback
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        raise _outcome_unknown() from None
    except Exception:
        if commit_confirmed:
            raise _outcome_unknown() from None
        raise _unavailable() from None


def _append_memory_fact_in_transaction(
    session,
    scope,
    *,
    event_type,
    actor_id,
    payload,
    preceding=None,
):
    """Append and validate a provisional Memory fact in its caller's writer."""
    written = session.events.append_in_current_transaction(
        scope=scope,
        event_type=event_type,
        actor_id=actor_id,
        source=MEMORY_OPERATION_EVENT_SOURCE,
        payload=payload,
    )
    checkpoint = session.transactions.phase_checkpoint(scope)
    _require_exact_event(
        written, expected=None, event_type=event_type, actor_id=actor_id, payload=payload
    )
    if type(preceding) is Event and written.sequence <= preceding.sequence:
        raise _MemoryOperationFactInvariantError
    readback = session.events.get_event(written.id)
    _require_exact_event(
        readback, expected=written, event_type=event_type, actor_id=actor_id, payload=payload
    )
    session.transactions.require_phase_unchanged(scope, checkpoint)
    return readback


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
                or intent._outcome_taken is not False
                or intent._outcome_payload is not None
                or intent._seal != _intent_token_seal(intent)
                or resolve_home(intent._app_home) != intent._app_home
            ):
                raise _MemoryOperationFactInvariantError
            participant = _participant_metadata(intent._participant, intent._participant_snapshot)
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


def _participant_metadata(
    participant: object,
    snapshot: _PreparedMemoryParticipantSnapshot | None,
) -> PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant:
    """Keep original custody separate from the immutable facts used by events."""
    if snapshot is None:
        return _require_exact_participant(participant)
    if (
        type(snapshot) is not _PreparedMemoryParticipantSnapshot
        or snapshot.participant_token is not participant
    ):
        raise _MemoryOperationFactInvariantError
    return snapshot._materialize()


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
        id(intent._participant_snapshot),
        intent._intent_event,
        intent._caller_owned_outcome,
        id(intent._storage_provider),
        intent._storage_history,
    )


def _intent_draft_seal(draft: _PreparedMemoryOperationIntentDraft) -> tuple[Any, ...]:
    return (
        draft._guard,
        draft._app_home,
        draft._operation_id,
        draft._parent_operation_id,
        id(draft._participant),
        id(draft._participant_snapshot),
        draft._payload,
    )


def _inspect_intent_draft(draft: object) -> _PreparedMemoryOperationIntentDraft:
    if type(draft) is not _PreparedMemoryOperationIntentDraft:
        raise _unavailable()
    try:
        with draft._lock:
            if (
                draft._guard is not _PREPARED_INTENT_DRAFT_SENTINEL
                or draft._claimed is not False
                or draft._seal != _intent_draft_seal(draft)
                or resolve_home(draft._app_home) != draft._app_home
            ):
                raise _MemoryOperationFactInvariantError
            participant = _participant_metadata(draft._participant, draft._participant_snapshot)
            expected = memory_operation_intent_payload(
                operation_id=draft._operation_id,
                parent_operation_id=draft._parent_operation_id,
                binding=participant.binding,
                authority_scope=participant.authority_scope,
                payload_persisted=False,
                response_data_persisted=False,
            )
            if draft._payload != expected:
                raise _MemoryOperationFactInvariantError
        return draft
    except Exception:
        raise _unavailable() from None


def _claim_intent_draft(draft: object) -> _PreparedMemoryOperationIntentDraft:
    inspected = _inspect_intent_draft(draft)
    try:
        with inspected._lock:
            if inspected._claimed is not False:
                raise _MemoryOperationFactInvariantError
            inspected._claimed = True
        return inspected
    except Exception:
        raise _unavailable() from None


def _require_operation_id_unused(
    events: ConversationEventStore,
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
    events: ConversationEventStore,
    *,
    operation_id: str,
) -> tuple[tuple[Event, ...], tuple[Event, ...]]:
    try:
        # A valid operation has at most one intent and one outcome; a third
        # matching fact is sufficient to retain any cardinality violation.
        facts = events.list_events_by_type(
            event_types=_MEMORY_OPERATION_FACT_EVENT_TYPES, operation_id=operation_id, limit=3
        )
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
        if parsed["operation_id"] != operation_id:
            raise _MemoryOperationFactInvariantError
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
