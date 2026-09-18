from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    validate_memory_revectorize_job_authorization_state,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MemoryRevectorizationValidationError,
)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeJobAuthorizationRecord:
    """Durable lifecycle projection for one non-bearer Job authorization."""

    authorization: MemoryRevectorizeJobAuthorization
    authorization_digest: str
    state: MemoryRevectorizeJobAuthorizationState
    acquisition_generation: int
    created_at: str
    updated_at: str
    last_acquired_at: str | None
    cancel_requested_at: str | None
    cutover_reserved_at: str | None
    invalidated_at: str | None

    def __post_init__(self) -> None:
        if type(self.authorization) is not MemoryRevectorizeJobAuthorization:
            raise MemoryRevectorizationValidationError(
                "authorization must be a MemoryRevectorizeJobAuthorization."
            )
        if type(self.authorization_digest) is not str:
            raise MemoryRevectorizationValidationError("authorization_digest must be a string.")
        if self.authorization_digest != self.authorization.digest:
            raise MemoryRevectorizationValidationError(
                "authorization_digest does not match authorization."
            )
        object.__setattr__(
            self,
            "state",
            validate_memory_revectorize_job_authorization_state(self.state),
        )
        if type(self.acquisition_generation) is not int:
            raise MemoryRevectorizationValidationError("acquisition_generation must be an integer.")
        if self.acquisition_generation < 0:
            raise MemoryRevectorizationValidationError(
                "acquisition_generation must not be negative."
            )
        _require_timestamp("created_at", self.created_at)
        _require_timestamp("updated_at", self.updated_at)
        _require_optional_timestamp("last_acquired_at", self.last_acquired_at)
        _require_optional_timestamp("cancel_requested_at", self.cancel_requested_at)
        _require_optional_timestamp("cutover_reserved_at", self.cutover_reserved_at)
        _require_optional_timestamp("invalidated_at", self.invalidated_at)
        if (self.acquisition_generation == 0) != (self.last_acquired_at is None):
            raise MemoryRevectorizationValidationError(
                "acquisition generation and last_acquired_at are inconsistent."
            )
        _validate_lifecycle_timestamps(self)

    @property
    def job_id(self) -> str:
        return self.authorization.job_id

    @property
    def provider_id(self) -> str:
        return self.authorization.payload["provider"]["provider_id"]

    @property
    def provider_plugin_id(self) -> str:
        return self.authorization.payload["provider"]["provider_plugin_id"]

    @property
    def memory_scope_id(self) -> str:
        return self.authorization.payload["memory_scope"]["memory_scope_id"]

    @property
    def memory_scope_digest(self) -> str:
        return self.authorization.payload["memory_scope"]["digest"]

    @property
    def authority_scope_schema_id(self) -> str:
        return self.authorization.payload["authority_scope"]["schema_id"]

    @property
    def authority_scope_digest(self) -> str:
        return self.authorization.payload["authority_scope"]["digest"]


class MemoryRevectorizeJobAuthorizationStore(Protocol):
    def create(
        self,
        *,
        authorization: MemoryRevectorizeJobAuthorization,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord: ...

    def get(self, job_id: str) -> MemoryRevectorizeJobAuthorizationRecord | None: ...

    def acquire(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        """Acquire one exact lifecycle lane and advance its stale-context fence.

        Batch execution must request ``active``. Restart reconciliation must
        explicitly request ``cancel_requested`` or ``cutover_reserved``; the
        returned reconciliation state never authorizes batch work.
        """

        ...

    def reserve_cutover(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        """Reserve cutover only against the exact sealed plugin-settings revision."""

        ...

    def transition(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        expected_acquisition_generation: int,
        state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord: ...


def _require_timestamp(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a non-empty unpadded string."
        )
    return value


def _require_optional_timestamp(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return _require_timestamp(field_name, value)


def _validate_lifecycle_timestamps(
    record: MemoryRevectorizeJobAuthorizationRecord,
) -> None:
    state = record.state
    if state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
        if any(
            timestamp is not None
            for timestamp in (
                record.cancel_requested_at,
                record.cutover_reserved_at,
                record.invalidated_at,
            )
        ):
            raise MemoryRevectorizationValidationError(
                "active authorization has terminal lifecycle timestamps."
            )
        return
    if state is MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED:
        if (
            record.cancel_requested_at is None
            or record.cutover_reserved_at is not None
            or record.invalidated_at is not None
        ):
            raise MemoryRevectorizationValidationError(
                "cancel-requested authorization timestamps are invalid."
            )
        return
    if state is MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED:
        if (
            record.cancel_requested_at is not None
            or record.cutover_reserved_at is None
            or record.invalidated_at is not None
        ):
            raise MemoryRevectorizationValidationError(
                "cutover-reserved authorization timestamps are invalid."
            )
        return
    if record.invalidated_at is None:
        raise MemoryRevectorizationValidationError(
            "invalidated authorization requires invalidated_at."
        )
    if record.cancel_requested_at is not None and record.cutover_reserved_at is not None:
        raise MemoryRevectorizationValidationError(
            "authorization cannot record both cancellation and cutover reservation."
        )
