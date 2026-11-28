from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .acquisition import (
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
)

__all__: tuple[str, ...] = ()

_TERMINAL_COMMITTED_REASON = "Memory revectorization terminal reconciliation committed."
_TERMINAL_UNAVAILABLE_REASON = "Memory revectorization terminal reconciliation unavailable."
_TERMINAL_OUTCOME_UNKNOWN_REASON = "Memory revectorization terminal reconciliation outcome unknown."


class _MemoryRevectorizationTerminalKind(StrEnum):
    """Closed host-only reasons for terminalizing a revectorization Job."""

    PROMOTION = "promotion"
    ABANDONMENT = "abandonment"


class _MemoryRevectorizationTerminalReconciliationState(StrEnum):
    COMMITTED = "committed"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationTerminalReconciliationResult:
    state: _MemoryRevectorizationTerminalReconciliationState
    reason: str

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationTerminalReconciliationState:
            raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
        expected_reason = {
            _MemoryRevectorizationTerminalReconciliationState.COMMITTED: (
                _TERMINAL_COMMITTED_REASON
            ),
            _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE: (
                _TERMINAL_UNAVAILABLE_REASON
            ),
            _MemoryRevectorizationTerminalReconciliationState.OUTCOME_UNKNOWN: (
                _TERMINAL_OUTCOME_UNKNOWN_REASON
            ),
        }[self.state]
        if self.reason != expected_reason:
            raise ValueError(_TERMINAL_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True)
class _TerminalTransition:
    lane: _MemoryRevectorizationJobAcquisitionLane
    authorization_state: MemoryRevectorizeJobAuthorizationState
    job_state: JobState


_TERMINAL_TRANSITIONS = {
    _MemoryRevectorizationTerminalKind.PROMOTION: _TerminalTransition(
        lane=_MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
        authorization_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        job_state=JobState.COMPLETED,
    ),
    _MemoryRevectorizationTerminalKind.ABANDONMENT: _TerminalTransition(
        lane=_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
        authorization_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        job_state=JobState.CANCELLED,
    ),
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _reconcile_memory_revectorization_terminal(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    acquisition: _MemoryRevectorizationJobAcquisition,
    terminal_kind: _MemoryRevectorizationTerminalKind,
    clock: Callable[[], datetime] = _utc_now,
) -> _MemoryRevectorizationTerminalReconciliationResult:
    """Invalidate one exact authorization before terminalizing its Job."""

    try:
        exact_home = _require_app_home(app_home)
        exact_acquisition = _require_acquisition(acquisition)
        exact_kind = _require_terminal_kind(terminal_kind)
        transition = _TERMINAL_TRANSITIONS[exact_kind]
        if exact_acquisition.lane is not transition.lane:
            raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
        now = _timestamp_string(clock())

        outcome = _MemoryRevectorizationTerminalReconciliationState.COMMITTED
        with storage_provider.session() as session:
            transactions = session
            runtime_store = session.runtime
            authorization_store = session.memory_authorizations
            runtime_service = RuntimeService(
                runtime=runtime_store,
                events=session.events,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                job = runtime_store.get_job(exact_acquisition.job.id)
                record = authorization_store.get(exact_acquisition.job.id)
                _revalidate_exact_acquisition(
                    acquisition=exact_acquisition,
                    job=job,
                    record=record,
                )
                if job is None or record is None:
                    raise ValueError(_TERMINAL_UNAVAILABLE_REASON)

                if record.state is not transition.authorization_state:
                    raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
                invalidated = authorization_store.transition(
                    job_id=job.id,
                    authorization_digest=record.authorization_digest,
                    expected_state=transition.authorization_state,
                    expected_acquisition_generation=(exact_acquisition.acquisition_generation),
                    state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                    now=now,
                )
                _require_exact_invalidation(
                    acquisition=exact_acquisition,
                    record=invalidated,
                )
                terminal_job = runtime_service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=transition.job_state,
                    actor_id=None,
                )
                if (
                    type(terminal_job) is not Job
                    or terminal_job.id != job.id
                    or terminal_job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
                    or terminal_job.state is not transition.job_state
                    or terminal_job.payload != job.payload
                ):
                    raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
    except TransactionOutcomeUnknownError:
        return _result(_MemoryRevectorizationTerminalReconciliationState.OUTCOME_UNKNOWN)
    except Exception:
        return _result(_MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE)

    _resolve_revectorization_operational_failure(
        app_home=exact_home,
        storage_provider=storage_provider,
        job_id=exact_acquisition.job.id,
        terminal_state=transition.job_state.value,
        acquisition_generation=exact_acquisition.acquisition_generation,
    )
    return _result(outcome)


def _resolve_revectorization_operational_failure(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    job_id: str,
    terminal_state: str,
    acquisition_generation: int,
) -> None:
    from contextlib import suppress

    from branespace.app.services.operational_failures.commands import (
        read_active_failure,
        resolve_observation,
    )
    from branespace.kernel.domain.substrate.branes import RelationTargetType
    from branespace.kernel.domain.substrate.operational_failures import FailureEvidence

    with suppress(Exception):
        active = read_active_failure(
            f"memory_revectorization:{job_id}",
            storage_provider=storage_provider,
        )
        if active is not None:
            resolve_observation(
                app_home,
                active.failure_id,
                active.revision,
                (
                    FailureEvidence(
                        RelationTargetType.JOB,
                        job_id,
                        f"{terminal_state}:{acquisition_generation}",
                    ),
                ),
                storage_provider=storage_provider,
            )


def _revalidate_exact_acquisition(
    *,
    acquisition: _MemoryRevectorizationJobAcquisition,
    job: Job | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> None:
    if (
        type(job) is not Job
        or job != acquisition.job
        or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state is not JobState.RUNNING
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record != acquisition.authorization_record
        or record.job_id != job.id
        or record.acquisition_generation != acquisition.acquisition_generation
    ):
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)

    metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
    acquired_metadata = MemoryRevectorizeJobMetadata.from_payload(acquisition.metadata.payload)
    authorization = MemoryRevectorizeJobAuthorization.from_payload(record.authorization.payload)
    acquired_authorization = MemoryRevectorizeJobAuthorization.from_payload(
        acquisition.authorization_record.authorization.payload
    )
    if (
        metadata.payload != job.payload
        or acquired_metadata.payload != acquisition.metadata.payload
        or metadata.payload != acquired_metadata.payload
        or metadata.digest != acquired_metadata.digest
        or authorization.payload != record.authorization.payload
        or acquired_authorization.payload != acquisition.authorization_record.authorization.payload
        or authorization.payload != acquired_authorization.payload
        or authorization.job_id != job.id
        or acquired_authorization.job_id != acquisition.job.id
        or authorization.digest != record.authorization_digest
        or acquired_authorization.digest != acquisition.authorization_record.authorization_digest
        or metadata.digest != authorization.payload["job_metadata_digest"]
        or acquisition.binding.schema_id != MEMORY_REVECTORIZE_BINDING_SCHEMA_ID
        or acquisition.binding.schema_id != metadata.payload["binding"]["schema_id"]
        or acquisition.binding.digest != metadata.payload["binding"]["digest"]
        or acquisition.binding.digest != authorization.payload["binding"]["digest"]
        or acquisition.authority_scope.schema_id != MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID
        or acquisition.authority_scope.schema_id != metadata.payload["authority_scope"]["schema_id"]
        or acquisition.authority_scope.digest != metadata.payload["authority_scope"]["digest"]
        or acquisition.authority_scope.digest != authorization.payload["authority_scope"]["digest"]
    ):
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)

    for field_name in (
        "job_type",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    ):
        if authorization.payload[field_name] != metadata.payload[field_name]:
            raise ValueError(_TERMINAL_UNAVAILABLE_REASON)


def _require_exact_invalidation(
    *,
    acquisition: _MemoryRevectorizationJobAcquisition,
    record: MemoryRevectorizeJobAuthorizationRecord,
) -> None:
    if (
        type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.job_id != acquisition.job.id
        or record.authorization_digest != acquisition.authorization_record.authorization_digest
        or record.authorization.payload != acquisition.authorization_record.authorization.payload
        or record.acquisition_generation != acquisition.acquisition_generation
        or record.state is not MemoryRevectorizeJobAuthorizationState.INVALIDATED
        or record.invalidated_at is None
    ):
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)


def _require_app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
    return value.expanduser().resolve()


def _require_acquisition(value: object) -> _MemoryRevectorizationJobAcquisition:
    if type(value) is not _MemoryRevectorizationJobAcquisition:
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
    value.__post_init__()
    return value


def _require_terminal_kind(value: object) -> _MemoryRevectorizationTerminalKind:
    if type(value) is not _MemoryRevectorizationTerminalKind:
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
    return value


def _timestamp_string(value: object) -> str:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(_TERMINAL_UNAVAILABLE_REASON)
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _result(
    state: _MemoryRevectorizationTerminalReconciliationState,
) -> _MemoryRevectorizationTerminalReconciliationResult:
    reason = {
        _MemoryRevectorizationTerminalReconciliationState.COMMITTED: (_TERMINAL_COMMITTED_REASON),
        _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE: (
            _TERMINAL_UNAVAILABLE_REASON
        ),
        _MemoryRevectorizationTerminalReconciliationState.OUTCOME_UNKNOWN: (
            _TERMINAL_OUTCOME_UNKNOWN_REASON
        ),
    }[state]
    return _MemoryRevectorizationTerminalReconciliationResult(
        state=state,
        reason=reason,
    )
