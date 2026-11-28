"""Durable content-free fence preventing replay of uncertain rebuild embeddings."""

from __future__ import annotations

from uuid import UUID

from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from ..provider.checkpoints import _require_exact_current_job_authorization
from .reacquisition import _MemoryRevectorizationReacquiredProviderAttempt

__all__: tuple[str, ...] = ()

MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE = "kernel.memory.revectorization"
MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE = (
    "kernel.memory_revectorization.embedding_dispatch.started"
)
MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE = (
    "kernel.memory_revectorization.embedding_dispatch.settled"
)

_STARTED_FIELDS = frozenset(
    {
        "schema_version",
        "job_id",
        "job_authorization_digest",
        "acquisition_generation",
        "attempt_id",
    }
)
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


def has_unresolved_embedding_dispatch(
    session: ConversationStorageSession,
    *,
    job_id: str,
    authorization_digest: str,
) -> bool:
    """Return True if any rebuild embedding dispatch is unsettled or unreadable."""
    events = session.events.list_events_by_type(
        event_types=(
            MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
            MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
        ),
        job_id=job_id,
    )
    started: set[tuple[int, str]] = set()
    settled: set[tuple[int, str]] = set()
    for event in events:
        if event.source != MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE:
            return True
        payload = event.payload
        if not isinstance(payload, dict):
            try:
                keys = frozenset(payload)
            except Exception:
                return True
        else:
            keys = frozenset(payload)
        is_started = event.event_type == (
            MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE
        )
        expected_fields = _STARTED_FIELDS if is_started else _SETTLED_FIELDS
        if keys != expected_fields:
            return True
        generation = payload["acquisition_generation"]
        attempt_id = _require_canonical_uuid(payload["attempt_id"])
        if (
            type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["job_id"] != job_id
            or payload["job_authorization_digest"] != authorization_digest
            or type(generation) is not int
            or generation < 1
            or attempt_id is None
        ):
            return True
        key = (generation, attempt_id)
        if is_started:
            if key in started:
                return True
            started.add(key)
        else:
            if payload["outcome"] not in _SETTLED_OUTCOMES or key not in started or key in settled:
                return True
            settled.add(key)
    return bool(started - settled)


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
                session, job_id=job_id, authorization_digest=auth_digest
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
    acquisition = attempt.acquisition
    with storage_provider.session() as session, session.transaction() as scope:
        session.events.append_in_current_transaction(
            scope=scope,
            event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
            actor_id=None,
            source=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
            payload={
                "schema_version": 1,
                "job_id": acquisition.job.id,
                "job_authorization_digest": acquisition.authorization_record.authorization_digest,
                "acquisition_generation": acquisition.acquisition_generation,
                "attempt_id": exact_attempt_id,
                "outcome": outcome,
            },
        )
