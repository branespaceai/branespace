"""Scoped projection persistence; implementations expose neither SQL nor sessions.

The host binds one exact maintenance operation and its admitted source batch.
These operations grant no model, source, DDL, checkpoint or promotion authority.
The provider retains its workflow and authors its validated receipt.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, TypeVar

from branespace.kernel.domain.relevance.host_projection_jobs import RelevanceHostProjectionOperation
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVector,
    MessageVectorCandidate,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationRecord,
    ProjectionPublicationState,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
    ProjectionOperationState,
)

_Result = TypeVar("_Result")


class ProjectionStorageUnavailable(RuntimeError):
    """The captured operation cannot access its selected-database state."""


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionStorageBinding:
    """Inert captured coordinates; these facts confer no storage authority."""

    job_id: str
    operation: RelevanceHostProjectionOperation
    request_digest: str
    phase: Literal["execute", "recover_receipt"]
    message_sources: tuple[MessageVectorCandidate, ...]


@dataclass(frozen=True, slots=True)
class ProjectionSeedPage:
    after_message_id: str | None
    copied: int
    complete: bool


class ProjectionStateTransaction(Protocol):
    """A callback-lifetime view of only the captured Job's persistence."""

    def operation(self) -> ProjectionOperationRecord | None: ...

    def operation_page(
        self, *, after_operation_id: str | None = None, limit: int = 64
    ) -> tuple[ProjectionOperationRecord, ...]: ...

    def generation(self) -> ProjectionGenerationRecord | None: ...

    def vector_count(self) -> int: ...

    def seed_vectors(self, *, after_message_id: str | None = None) -> ProjectionSeedPage:
        """Copy at most 32 vectors from the host-captured exact published base."""
        ...

    def save_operation(
        self, record: ProjectionOperationRecord, *, previous: ProjectionOperationRecord | None
    ) -> ProjectionOperationRecord: ...

    def save_generation(
        self, record: ProjectionGenerationRecord, *, previous: ProjectionGenerationRecord | None
    ) -> ProjectionGenerationRecord: ...

    def publish_vectors(self, vectors: tuple[MessageVector, ...]) -> None:
        """Publish only vectors for exact sources in the host-captured batch."""
        ...


class ProjectionStateStorage(Protocol):
    @property
    def binding(self) -> ProjectionStorageBinding: ...

    def with_snapshot(self, work: Callable[[ProjectionStateTransaction], _Result]) -> _Result: ...

    def with_transaction(self, work: Callable[[ProjectionStateTransaction], _Result]) -> _Result:
        """Commit callback writes together, or roll them back together.

        A swallowed participant error still aborts the callback's transaction.
        Model calls must occur outside these callbacks. Retained callback views
        cannot be reused, and an uncertain transaction is never retried here.
        """
        ...


__all__ = (
    "MessageLexicalTerm",
    "MessageVector",
    "ProjectionGenerationRecord",
    "ProjectionOperationRecord",
    "ProjectionOperationState",
    "ProjectionPublicationState",
    "ProjectionStateStorage",
    "ProjectionSeedPage",
    "ProjectionStateTransaction",
    "ProjectionStorageBinding",
    "ProjectionStorageUnavailable",
)
