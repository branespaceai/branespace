"""Durable content-free fence preventing replay of uncertain rebuild embeddings."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from ..provider.checkpoints import _require_exact_current_job_authorization
from .reacquisition import _MemoryRevectorizationReacquiredProviderAttempt

__all__: tuple[str, ...] = ()

MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE = "kernel.memory.revectorization"
MEMORY_REVECTORIZATION_DISPATCH_FENCE_ARMED_EVENT_TYPE = (
    "kernel.memory_revectorization.dispatch_fence.armed"
)
MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE = (
    "kernel.memory_revectorization.embedding_dispatch.started"
)
MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE = (
    "kernel.memory_revectorization.embedding_dispatch.settled"
)

_ARMED_FIELDS = frozenset(
    {
        "schema_version",
        "job_id",
        "parent_operation_id",
        "job_authorization_digest",
        "acquisition_generation",
    }
)
_STARTED_FIELDS = _ARMED_FIELDS | {"attempt_id"}
_SETTLED_FIELDS = _STARTED_FIELDS | {"outcome"}
_SETTLED_OUTCOMES = frozenset(
    ("succeeded", "not_dispatched", "provider_failed", "response_invalid")
)


def _require_canonical_uuid(value: object) -> str | None:
    if type(value) is not str or not value or value != value.strip():
        return None
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        return None
    return value if str(parsed) == value else None


def _payload_keys(payload: object) -> frozenset[str] | None:
    if isinstance(payload, dict):
        return frozenset(payload)
    try:
        return frozenset(payload)  # type: ignore[arg-type]
    except Exception:
        return None


def _parse_armed_event(
    event: Event,
    *,
    job_id: str,
    authorization_digest: str,
) -> int | None:
    if event.source != MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE:
        return None
    payload = event.payload
    if _payload_keys(payload) != _ARMED_FIELDS:
        return None
    generation = payload["acquisition_generation"]
    if (
        type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or payload["job_id"] != job_id
        or payload["parent_operation_id"] != job_id
        or payload["job_authorization_digest"] != authorization_digest
        or type(generation) is not int
        or generation < 1
    ):
        return None
    return generation


def _parse_dispatch_event(
    event: Event,
    *,
    job_id: str,
    authorization_digest: str,
    is_started: bool,
) -> tuple[int, str] | None:
    if event.source != MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE:
        return None
    payload = event.payload
    keys = _payload_keys(payload)
    expected_fields = _STARTED_FIELDS if is_started else _SETTLED_FIELDS
    if keys != expected_fields:
        return None
    generation = payload["acquisition_generation"]
    attempt_id = _require_canonical_uuid(payload["attempt_id"])
    if (
        type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or payload["job_id"] != job_id
        or payload["parent_operation_id"] != job_id
        or payload["job_authorization_digest"] != authorization_digest
        or type(generation) is not int
        or generation < 1
        or attempt_id is None
    ):
        return None
    if not is_started and payload["outcome"] not in _SETTLED_OUTCOMES:
        return None
    return (generation, attempt_id)


def _read_tail_events(
    session: ConversationStorageSession,
    *,
    job_id: str,
    event_type: str,
    limit: int = 2,
) -> tuple[Event, ...]:
    read_tail = getattr(session.events, "read_latest_correlated_events", None)
    if callable(read_tail):
        return read_tail(
            parent_operation_id=job_id,
            event_type=event_type,
            limit=limit,
        )
    events = session.events.list_events_by_type(
        event_types=(event_type,),
        job_id=job_id,
    )
    return tuple(reversed(events[-limit:]))


def record_dispatch_fence_armed_in_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    job_id: str,
    authorization_digest: str,
    acquisition_generation: int,
) -> None:
    """Atomically record that this ACTIVE_BATCH acquisition runs under a dispatch fence."""
    if type(acquisition_generation) is not int or acquisition_generation < 1:
        raise ValueError("Memory revectorization dispatch fence generation is invalid.")
    session.events.append_in_current_transaction(
        scope=scope,
        event_type=MEMORY_REVECTORIZATION_DISPATCH_FENCE_ARMED_EVENT_TYPE,
        actor_id=None,
        source=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
        payload={
            "schema_version": 1,
            "job_id": job_id,
            "parent_operation_id": job_id,
            "job_authorization_digest": authorization_digest,
            "acquisition_generation": acquisition_generation,
        },
    )


def _resolve_effective_generation(
    session: ConversationStorageSession,
    *,
    job_id: str,
    authorization_digest: str,
    acquisition_generation: int | None,
) -> int | None:
    if acquisition_generation is not None:
        return acquisition_generation
    store = getattr(session, "memory_authorizations", None)
    if store is None:
        return None
    record = store.get(job_id)
    if record is None or record.authorization_digest != authorization_digest:
        return None
    return record.acquisition_generation


def find_unresolved_embedding_dispatch(
    session: ConversationStorageSession,
    *,
    job_id: str,
    authorization_digest: str,
    acquisition_generation: int | None = None,
) -> tuple[bool, Event | None]:
    """Check the bounded tail (<= 5 rows) for an unfenced, unsettled, or corrupt dispatch."""
    effective_generation = _resolve_effective_generation(
        session,
        job_id=job_id,
        authorization_digest=authorization_digest,
        acquisition_generation=acquisition_generation,
    )
    if effective_generation is not None and effective_generation >= 1:
        armed = _read_tail_events(
            session,
            job_id=job_id,
            event_type=MEMORY_REVECTORIZATION_DISPATCH_FENCE_ARMED_EVENT_TYPE,
            limit=1,
        )
        if not armed:
            return True, None
        armed_generation = _parse_armed_event(
            armed[0],
            job_id=job_id,
            authorization_digest=authorization_digest,
        )
        if armed_generation is None or armed_generation != effective_generation:
            return True, armed[0]
    starts = _read_tail_events(
        session,
        job_id=job_id,
        event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
        limit=2,
    )
    settles = _read_tail_events(
        session,
        job_id=job_id,
        event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
        limit=2,
    )
    if not starts and not settles:
        return False, None
    start_keys: list[tuple[int, str]] = []
    for event in starts:
        parsed = _parse_dispatch_event(
            event,
            job_id=job_id,
            authorization_digest=authorization_digest,
            is_started=True,
        )
        if parsed is None:
            return True, event
        start_keys.append(parsed)
    settle_keys: list[tuple[int, str]] = []
    for event in settles:
        parsed = _parse_dispatch_event(
            event,
            job_id=job_id,
            authorization_digest=authorization_digest,
            is_started=False,
        )
        if parsed is None:
            return True, event
        settle_keys.append(parsed)
    if not starts:
        return True, settles[0]
    if not settles:
        return True, starts[0]
    if (
        effective_generation is not None
        and effective_generation >= 1
        and start_keys[0][0] > effective_generation
    ):
        return True, starts[0]
    latest_start, latest_settle = starts[0], settles[0]
    if latest_settle.sequence <= latest_start.sequence or settle_keys[0] != start_keys[0]:
        return True, latest_start
    if len(settles) == 2:
        prev_settle = settles[1]
        if prev_settle.sequence > latest_start.sequence:
            return True, latest_settle
        if len(starts) < 2:
            return True, prev_settle
        prev_start = starts[1]
        if (
            prev_settle.sequence <= prev_start.sequence
            or settle_keys[1] != start_keys[1]
            or start_keys[0] == start_keys[1]
        ):
            return True, prev_start
    elif len(starts) == 2:
        return True, starts[1]
    return False, None


def has_unresolved_embedding_dispatch(
    session: ConversationStorageSession,
    *,
    job_id: str,
    authorization_digest: str,
    acquisition_generation: int | None = None,
) -> bool:
    """Return True if any rebuild embedding dispatch is unfenced, unsettled, or unreadable."""
    unresolved, _ = find_unresolved_embedding_dispatch(
        session,
        job_id=job_id,
        authorization_digest=authorization_digest,
        acquisition_generation=acquisition_generation,
    )
    return unresolved


def _settled_payload(
    *,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    exact_attempt_id: str,
    outcome: str,
) -> dict[str, Any]:
    acquisition = attempt.acquisition
    job_id = acquisition.job.id
    return {
        "schema_version": 1,
        "job_id": job_id,
        "parent_operation_id": job_id,
        "job_authorization_digest": acquisition.authorization_record.authorization_digest,
        "acquisition_generation": acquisition.acquisition_generation,
        "attempt_id": exact_attempt_id,
        "outcome": outcome,
    }


def record_embedding_dispatch_started(
    *,
    storage_provider: ConversationStorageProvider,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    attempt_id: str,
) -> str | None:
    """Persist pre-dispatch intent right before provider entry; refuse if unresolved."""
    exact_attempt_id = _require_canonical_uuid(attempt_id)
    if exact_attempt_id is None:
        return "unavailable"
    acquisition = attempt.acquisition
    job_id = acquisition.job.id
    auth_digest = acquisition.authorization_record.authorization_digest
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            job = session.runtime.get_job(job_id)
            record = session.memory_authorizations.get(job_id)
            try:
                _require_exact_current_job_authorization(attempt=attempt, job=job, record=record)
            except Exception:
                return "authority_denied"
            if record is None or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE:
                return "authority_denied"
            if has_unresolved_embedding_dispatch(
                session,
                job_id=job_id,
                authorization_digest=auth_digest,
                acquisition_generation=record.acquisition_generation,
            ):
                raise TransactionOutcomeUnknownError(
                    "Memory revectorization embedding dispatch is unresolved."
                )
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                actor_id=None,
                source=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
                payload={
                    "schema_version": 1,
                    "job_id": job_id,
                    "parent_operation_id": job_id,
                    "job_authorization_digest": auth_digest,
                    "acquisition_generation": acquisition.acquisition_generation,
                    "attempt_id": exact_attempt_id,
                },
            )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        raise
    except Exception:
        return "unavailable"
    return None


def record_embedding_dispatch_settled_in_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    attempt_id: str,
    outcome: str,
) -> None:
    """Append settlement inside the caller's atomic transaction."""
    exact_attempt_id = _require_canonical_uuid(attempt_id)
    if exact_attempt_id is None or outcome not in _SETTLED_OUTCOMES:
        raise ValueError("Memory revectorization embedding settlement is invalid.")
    session.events.append_in_current_transaction(
        scope=scope,
        event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
        actor_id=None,
        source=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
        payload=_settled_payload(
            attempt=attempt,
            exact_attempt_id=exact_attempt_id,
            outcome=outcome,
        ),
    )


def record_embedding_dispatch_settled(
    *,
    storage_provider: ConversationStorageProvider,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    attempt_id: str,
    outcome: str,
) -> None:
    """Close one known non-uncertain embedding dispatch so later batches may proceed."""
    exact_attempt_id = _require_canonical_uuid(attempt_id)
    if exact_attempt_id is None or outcome not in _SETTLED_OUTCOMES:
        raise ValueError("Memory revectorization embedding settlement is invalid.")
    with storage_provider.session() as session, session.transaction() as scope:
        record_embedding_dispatch_settled_in_transaction(
            session=session,
            scope=scope,
            attempt=attempt,
            attempt_id=exact_attempt_id,
            outcome=outcome,
        )


def record_embedding_dispatch_not_dispatched_if_started(
    *,
    storage_provider: ConversationStorageProvider,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    attempt_id: str,
) -> bool:
    """Settle only this exact attempt as not_dispatched if its intent committed.

    Returns True only when the fence is proven clean after reconciliation.
    """
    exact_attempt_id = _require_canonical_uuid(attempt_id)
    if exact_attempt_id is None:
        return False
    acquisition = attempt.acquisition
    job_id = acquisition.job.id
    auth_digest = acquisition.authorization_record.authorization_digest
    target_key = (acquisition.acquisition_generation, exact_attempt_id)
    with storage_provider.session() as session, session.transaction() as scope:
        starts = _read_tail_events(
            session,
            job_id=job_id,
            event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
            limit=2,
        )
        settles = _read_tail_events(
            session,
            job_id=job_id,
            event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
            limit=2,
        )
        latest_start = starts[0] if starts else None
        latest_start_key = (
            None
            if latest_start is None
            else _parse_dispatch_event(
                latest_start,
                job_id=job_id,
                authorization_digest=auth_digest,
                is_started=True,
            )
        )
        already_settled = bool(
            latest_start is not None
            and settles
            and settles[0].sequence > latest_start.sequence
            and _parse_dispatch_event(
                settles[0],
                job_id=job_id,
                authorization_digest=auth_digest,
                is_started=False,
            )
            == target_key
        )
        if latest_start_key == target_key and not already_settled:
            record_embedding_dispatch_settled_in_transaction(
                session=session,
                scope=scope,
                attempt=attempt,
                attempt_id=exact_attempt_id,
                outcome="not_dispatched",
            )
        return not has_unresolved_embedding_dispatch(
            session,
            job_id=job_id,
            authorization_digest=auth_digest,
            acquisition_generation=acquisition.acquisition_generation,
        )


class _MemoryRevectorizationEmbeddingDispatchFence:
    """Host-only coordinator coupling embedding dispatch fences with commit_page."""

    __slots__ = (
        "_storage_provider",
        "_attempt",
        "_last_read_page",
        "_last_read_cursor",
        "_inflight_attempt",
        "_pending",
        "_pending_cursor",
        "_pending_items",
        "_staged_commit_cursor",
        "_staged_commit_items",
        "_settled_in_tx",
    )

    def __init__(
        self,
        *,
        storage_provider: ConversationStorageProvider,
        attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    ) -> None:
        self._storage_provider = storage_provider
        self._attempt = attempt
        self._last_read_page: tuple[tuple[str, str, int], ...] | None = None
        self._last_read_cursor: tuple[int, str] | None = None
        self._inflight_attempt: (
            tuple[str, tuple[int, str] | None, tuple[tuple[str, int], ...]] | None
        ) = None
        self._pending: str | None = None
        self._pending_cursor: tuple[int, str] | None = None
        self._pending_items: tuple[tuple[str, int], ...] | None = None
        self._staged_commit_cursor: tuple[int, str] | None = None
        self._staged_commit_items: tuple[tuple[str, int], ...] | None = None
        self._settled_in_tx: str | None = None

    @property
    def has_pending(self) -> bool:
        return self._pending is not None

    def observe_read_page(
        self,
        page: object,
        *,
        expected_cursor: tuple[int, str] | None = None,
    ) -> None:
        from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate

        if type(page) is not tuple or any(
            type(item) is not MemoryRebuildCandidate for item in page
        ):
            self._last_read_page = None
            self._last_read_cursor = None
            return
        self._last_read_page = tuple(
            (item.proposition, item.memory_id, item.revision) for item in page
        )
        self._last_read_cursor = expected_cursor

    def bind_dispatch(self, attempt_id: str, text_inputs: tuple[str, ...]) -> bool:
        last_page = self._last_read_page
        last_cursor = self._last_read_cursor
        self._last_read_page = None
        self._last_read_cursor = None
        if (
            last_page is None
            or not text_inputs
            or len(text_inputs) > len(last_page)
            or tuple(proposition for proposition, _, _ in last_page[: len(text_inputs)])
            != text_inputs
        ):
            self._inflight_attempt = None
            return False
        bound_items = tuple(
            (memory_id, revision) for _, memory_id, revision in last_page[: len(text_inputs)]
        )
        self._inflight_attempt = (attempt_id, last_cursor, bound_items)
        return True

    def start(self, attempt_id: str) -> str | None:
        return record_embedding_dispatch_started(
            storage_provider=self._storage_provider,
            attempt=self._attempt,
            attempt_id=attempt_id,
        )

    def settle(self, attempt_id: str, outcome: str) -> None:
        self._inflight_attempt = None
        record_embedding_dispatch_settled(
            storage_provider=self._storage_provider,
            attempt=self._attempt,
            attempt_id=attempt_id,
            outcome=outcome,
        )

    def settle_non_dispatched_if_started(self, attempt_id: str) -> bool:
        self._inflight_attempt = None
        return record_embedding_dispatch_not_dispatched_if_started(
            storage_provider=self._storage_provider,
            attempt=self._attempt,
            attempt_id=attempt_id,
        )

    def hold_for_commit(self, attempt_id: str) -> None:
        inflight = self._inflight_attempt
        self._inflight_attempt = None
        self._pending = attempt_id
        if inflight is not None and inflight[0] == attempt_id:
            self._pending_cursor = inflight[1]
            self._pending_items = inflight[2]
        else:
            self._pending_cursor = None
            self._pending_items = None
        self._settled_in_tx = None

    def stage_commit_page(
        self,
        items: tuple[tuple[str, int], ...] | None,
        *,
        expected_cursor: tuple[int, str] | None = None,
    ) -> None:
        self._staged_commit_items = items
        self._staged_commit_cursor = expected_cursor

    def settle_in_commit_transaction(
        self,
        session: ConversationStorageSession,
        scope: TransactionScope,
    ) -> None:
        pending = self._pending
        if (
            pending is None
            or self._pending_items is None
            or self._staged_commit_items != self._pending_items
            or self._staged_commit_cursor != self._pending_cursor
        ):
            return
        record_embedding_dispatch_settled_in_transaction(
            session=session,
            scope=scope,
            attempt=self._attempt,
            attempt_id=pending,
            outcome="succeeded",
        )
        self._settled_in_tx = pending

    def clear_in_tx(self) -> None:
        self._settled_in_tx = None
        self._staged_commit_cursor = None
        self._staged_commit_items = None

    def confirm_committed(self) -> bool:
        if self._pending is None:
            return True
        if self._settled_in_tx == self._pending:
            self._pending = None
            self._pending_cursor = None
            self._pending_items = None
            self._settled_in_tx = None
            self._staged_commit_cursor = None
            self._staged_commit_items = None
            return True
        return False
