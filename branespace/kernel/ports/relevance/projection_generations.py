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

    def get(self, *, job_id: str) -> ProjectionGenerationRecord | None:
        """Read provider progress under the caller's coherent selected snapshot."""
        ...
