"""Selected-storage publication progress; Core retains generation identity."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ProjectionGenerationError(ValueError):
    """Content-free failure of generation publication custody."""


class ProjectionPublicationState(StrEnum):
    BUILDING = "building"
    READY = "ready"
    ABANDONED = "abandoned"


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionGenerationRecord:
    job_id: str
    base_job_id: str | None
    created_operation_id: str
    last_operation_id: str
    state: ProjectionPublicationState
    indexed_through_revision: int
    inherited_state_materialized: bool
    revision: int

    def __post_init__(self) -> None:
        for value in (self.job_id, self.created_operation_id, self.last_operation_id):
            require_journal_identity(value)
        if self.base_job_id is not None:
            require_journal_identity(self.base_job_id)
        if (
            self.base_job_id == self.job_id
            or type(self.state) is not ProjectionPublicationState
            or type(self.inherited_state_materialized) is not bool
            or (self.base_job_id is None and self.inherited_state_materialized)
            or any(
                type(value) is not int or not 0 <= value <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
                for value in (self.revision, self.indexed_through_revision)
            )
        ):
            raise ProjectionGenerationError("Projection generation record is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionRetirementRecord:
    """Immutable receipt custody for an exact, still-frozen Core Job.

    The request binds its retained in-flight operation, generation and current
    recovery provider. Retirement does not resolve that operation's outcome.
    """

    job_id: str
    request_digest: str

    def __post_init__(self) -> None:
        require_journal_identity(self.job_id)
        if (
            type(self.request_digest) is not str
            or len(self.request_digest) != 71
            or not self.request_digest.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in self.request_digest[7:])
        ):
            raise ProjectionGenerationError("Projection retirement request is invalid.")


class RelevanceProjectionGenerationStore(Protocol):
    def save(
        self,
        *,
        record: ProjectionGenerationRecord,
        previous: ProjectionGenerationRecord | None,
        scope: TransactionScope,
    ) -> ProjectionGenerationRecord:
        """Keep exact provider progress with its journal in the caller's writer.

        Initial building state requires the Core-opened reserved operation.
        Progress/readiness needs the corresponding completed journal entry;
        abandonment requires a retained abort. This does not validate provider
        proofs, settle Core's checkpoint, promote query eligibility, or authorize
        an external effect. The owner must validate those facts first.
        """
        ...

    def retire(
        self, *, record: ProjectionRetirementRecord, scope: TransactionScope
    ) -> ProjectionRetirementRecord:
        """Retain exact retirement and remove only this unfinished Job's vectors.

        Requires the caller's writer and an OUTCOME_UNKNOWN Core Job with its
        retained operation. Preserve journal, Core history and any promoted
        base. Do not invent a generation when none exists. The caller owns
        operator authorization and receipt validation; this grants neither.
        """
        ...

    def get_retirement(self, *, job_id: str) -> ProjectionRetirementRecord | None:
        """Read retained retirement without creating or settling anything."""
        ...

    def get(self, *, job_id: str) -> ProjectionGenerationRecord | None:
        """Read provider progress under the caller's coherent selected snapshot."""
        ...
