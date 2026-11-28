from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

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

__all__: tuple[str, ...] = ()

_ACQUISITION_ACQUIRED_REASON = "Memory revectorization Job acquired."
_ACQUISITION_UNAVAILABLE_REASON = "Memory revectorization Job acquisition unavailable."
_ACQUISITION_OUTCOME_UNKNOWN_REASON = "Memory revectorization Job acquisition outcome unknown."


class _MemoryRevectorizationJobAcquisitionLane(StrEnum):
    """Closed execution lanes; only the active lane authorizes batch work."""

    ACTIVE_BATCH = "active_batch"
    CANCEL_REQUESTED_RECONCILIATION = "cancel_requested_reconciliation"
    CUTOVER_RESERVED_RECONCILIATION = "cutover_reserved_reconciliation"

    @property
    def authorization_state(self) -> MemoryRevectorizeJobAuthorizationState:
        return {
            self.ACTIVE_BATCH: MemoryRevectorizeJobAuthorizationState.ACTIVE,
            self.CANCEL_REQUESTED_RECONCILIATION: (
                MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED
            ),
            self.CUTOVER_RESERVED_RECONCILIATION: (
                MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
            ),
        }[self]

    @property
    def permits_model_batches(self) -> bool:
        return self is self.ACTIVE_BATCH


class _MemoryRevectorizationJobAcquisitionResultState(StrEnum):
    ACQUIRED = "acquired"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationSealedReference:
    schema_id: str
    digest: str

    def __post_init__(self) -> None:
        if type(self.schema_id) is not str or not self.schema_id:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if not _is_sha256_digest(self.digest):
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationJobAcquisition:
    """Exact durable evidence for one newly fenced runner context."""

    lane: _MemoryRevectorizationJobAcquisitionLane
    job: Job
    authorization_record: MemoryRevectorizeJobAuthorizationRecord
    metadata: MemoryRevectorizeJobMetadata
    binding: _MemoryRevectorizationSealedReference
    authority_scope: _MemoryRevectorizationSealedReference
    acquisition_generation: int

    def __post_init__(self) -> None:
        if type(self.lane) is not _MemoryRevectorizationJobAcquisitionLane:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if type(self.job) is not Job or self.job.state is not JobState.RUNNING:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if type(self.authorization_record) is not MemoryRevectorizeJobAuthorizationRecord:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if type(self.metadata) is not MemoryRevectorizeJobMetadata:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if type(self.binding) is not _MemoryRevectorizationSealedReference:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if type(self.authority_scope) is not _MemoryRevectorizationSealedReference:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        authorization = self.authorization_record.authorization
        if (
            self.job.id != self.authorization_record.job_id
            or self.job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
            or self.metadata.payload != self.job.payload
            or self.metadata.digest != authorization.payload["job_metadata_digest"]
            or self.binding.schema_id != MEMORY_REVECTORIZE_BINDING_SCHEMA_ID
            or self.binding.schema_id != self.metadata.payload["binding"]["schema_id"]
            or self.binding.digest != self.metadata.payload["binding"]["digest"]
            or self.binding.digest != authorization.payload["binding"]["digest"]
            or self.authority_scope.schema_id != MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID
            or self.authority_scope.schema_id
            != self.metadata.payload["authority_scope"]["schema_id"]
            or self.authority_scope.digest != self.metadata.payload["authority_scope"]["digest"]
            or self.authority_scope.digest != authorization.payload["authority_scope"]["digest"]
        ):
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if (
            type(self.acquisition_generation) is not int
            or self.acquisition_generation < 1
            or self.acquisition_generation != self.authorization_record.acquisition_generation
        ):
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if self.authorization_record.state is not self.lane.authorization_state:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)

    @property
    def permits_model_batches(self) -> bool:
        return self.lane.permits_model_batches


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationJobAcquisitionResult:
    state: _MemoryRevectorizationJobAcquisitionResultState
    reason: str
    acquisition: _MemoryRevectorizationJobAcquisition | None

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationJobAcquisitionResultState:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        expected_reason = {
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED: (
                _ACQUISITION_ACQUIRED_REASON
            ),
            _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE: (
                _ACQUISITION_UNAVAILABLE_REASON
            ),
            _MemoryRevectorizationJobAcquisitionResultState.OUTCOME_UNKNOWN: (
                _ACQUISITION_OUTCOME_UNKNOWN_REASON
            ),
        }[self.state]
        if self.reason != expected_reason:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        if self.state is _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED:
            if type(self.acquisition) is not _MemoryRevectorizationJobAcquisition:
                raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
        elif self.acquisition is not None:
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _acquire_memory_revectorization_job(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    job_id: str,
    lane: _MemoryRevectorizationJobAcquisitionLane,
    clock: Callable[[], datetime] = _utc_now,
) -> _MemoryRevectorizationJobAcquisitionResult:
    """Acquire one exact durable Job lane without resolving any runtime provider."""

    try:
        _require_app_home(app_home)
        exact_job_id = _require_job_id(job_id)
        exact_lane = _require_lane(lane)
        now = _timestamp_string(clock())
        acquisition: _MemoryRevectorizationJobAcquisition | None = None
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
                job = runtime_store.get_job(exact_job_id)
                record = authorization_store.get(exact_job_id)
                metadata, binding, authority_scope = _revalidate_loaded_job_authorization(
                    job=job,
                    record=record,
                    lane=exact_lane,
                )
                if job is None or record is None:
                    raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
                if exact_lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
                    from .dispatch_fence import (
                        has_unresolved_embedding_dispatch,
                        record_dispatch_fence_armed_in_transaction,
                    )

                    if has_unresolved_embedding_dispatch(
                        session,
                        job_id=job.id,
                        authorization_digest=record.authorization_digest,
                        acquisition_generation=record.acquisition_generation,
                    ):
                        raise TransactionOutcomeUnknownError(_ACQUISITION_OUTCOME_UNKNOWN_REASON)
                if job.state is JobState.QUEUED:
                    job = runtime_service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=None,
                    )
                record = authorization_store.acquire(
                    job_id=job.id,
                    authorization_digest=record.authorization_digest,
                    expected_state=exact_lane.authorization_state,
                    now=now,
                )
                if exact_lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
                    record_dispatch_fence_armed_in_transaction(
                        session=session,
                        scope=scope,
                        job_id=job.id,
                        authorization_digest=record.authorization_digest,
                        acquisition_generation=record.acquisition_generation,
                    )
                acquisition = _materialize_acquisition(
                    lane=exact_lane,
                    job=job,
                    record=record,
                    metadata=metadata,
                    binding=binding,
                    authority_scope=authority_scope,
                )
    except TransactionOutcomeUnknownError:
        return _MemoryRevectorizationJobAcquisitionResult(
            state=_MemoryRevectorizationJobAcquisitionResultState.OUTCOME_UNKNOWN,
            reason=_ACQUISITION_OUTCOME_UNKNOWN_REASON,
            acquisition=None,
        )
    except Exception:
        return _MemoryRevectorizationJobAcquisitionResult(
            state=_MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
            reason=_ACQUISITION_UNAVAILABLE_REASON,
            acquisition=None,
        )

    if acquisition is None:
        return _MemoryRevectorizationJobAcquisitionResult(
            state=_MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
            reason=_ACQUISITION_UNAVAILABLE_REASON,
            acquisition=None,
        )
    return _MemoryRevectorizationJobAcquisitionResult(
        state=_MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        reason=_ACQUISITION_ACQUIRED_REASON,
        acquisition=acquisition,
    )


def _revalidate_loaded_job_authorization(
    *,
    job: Job | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
    lane: _MemoryRevectorizationJobAcquisitionLane,
) -> tuple[
    MemoryRevectorizeJobMetadata,
    _MemoryRevectorizationSealedReference,
    _MemoryRevectorizationSealedReference,
]:
    if (
        type(job) is not Job
        or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state not in (JobState.QUEUED, JobState.RUNNING)
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.job_id != job.id
        or record.state is not lane.authorization_state
    ):
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)

    metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
    authorization = MemoryRevectorizeJobAuthorization.from_payload(record.authorization.payload)
    if (
        metadata.payload != job.payload
        or authorization.payload != record.authorization.payload
        or authorization.job_id != job.id
        or authorization.digest != record.authorization_digest
        or metadata.digest != authorization.payload["job_metadata_digest"]
    ):
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)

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
            raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)

    binding = _sealed_reference(
        metadata.payload["binding"],
        expected_schema_id=MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    )
    authority_scope = _sealed_reference(
        metadata.payload["authority_scope"],
        expected_schema_id=MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    return metadata, binding, authority_scope


def _materialize_acquisition(
    *,
    lane: _MemoryRevectorizationJobAcquisitionLane,
    job: Job,
    record: MemoryRevectorizeJobAuthorizationRecord,
    metadata: MemoryRevectorizeJobMetadata,
    binding: _MemoryRevectorizationSealedReference,
    authority_scope: _MemoryRevectorizationSealedReference,
) -> _MemoryRevectorizationJobAcquisition:
    revalidated_metadata, revalidated_binding, revalidated_scope = (
        _revalidate_loaded_job_authorization(
            job=job,
            record=record,
            lane=lane,
        )
    )
    if (
        revalidated_metadata.payload != metadata.payload
        or revalidated_binding != binding
        or revalidated_scope != authority_scope
    ):
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    return _MemoryRevectorizationJobAcquisition(
        lane=lane,
        job=job,
        authorization_record=record,
        metadata=metadata,
        binding=binding,
        authority_scope=authority_scope,
        acquisition_generation=record.acquisition_generation,
    )


def _sealed_reference(
    value: Any,
    *,
    expected_schema_id: str,
) -> _MemoryRevectorizationSealedReference:
    if not isinstance(value, Mapping) or set(value) != {"schema_id", "digest"}:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    if value["schema_id"] != expected_schema_id:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    return _MemoryRevectorizationSealedReference(
        schema_id=value["schema_id"],
        digest=value["digest"],
    )


def _require_app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    return value.expanduser().resolve()


def _require_job_id(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    try:
        parsed = UUID(value)
    except ValueError, AttributeError, TypeError:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON) from None
    if str(parsed) != value:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    return value


def _require_lane(value: object) -> _MemoryRevectorizationJobAcquisitionLane:
    if type(value) is not _MemoryRevectorizationJobAcquisitionLane:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    return value


def _timestamp_string(value: object) -> str:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(_ACQUISITION_UNAVAILABLE_REASON)
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _is_sha256_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )
