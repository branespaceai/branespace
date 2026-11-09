"""Selected-storage publication progress; Core retains generation identity."""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    require_journal_identity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

if TYPE_CHECKING:
    from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
    from branespace.kernel.ports.relevance.record_vectors import RecordVectorReference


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
    base_inheritance_complete: bool
    revision: int

    def __post_init__(self) -> None:
        for value in (self.job_id, self.created_operation_id, self.last_operation_id):
            require_journal_identity(value)
        if self.base_job_id is not None:
            require_journal_identity(self.base_job_id)
        if (
            self.base_job_id == self.job_id
            or type(self.state) is not ProjectionPublicationState
            or type(self.base_inheritance_complete) is not bool
            or (self.base_job_id is None and self.base_inheritance_complete)
            or any(
                type(value) is not int or not 0 <= value <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
                for value in (self.revision, self.indexed_through_revision)
            )
        ):
            raise ProjectionGenerationError("Projection generation record is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionSourceTombstone:
    """One host-sealed logical facet removal; no model or deletion authority."""

    source_id: str
    version_id: str
    facet_id: str
    facet_declaration_digest: str

    def __post_init__(self) -> None:
        try:
            require_journal_identity(self.source_id)
            require_journal_identity(self.version_id)
        except ProjectionJournalError:
            raise ProjectionGenerationError("Projection source tombstone is invalid.") from None
        if (
            type(self.facet_id) is not str
            or re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", self.facet_id) is None
            or type(self.facet_declaration_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.facet_declaration_digest) is None
        ):
            raise ProjectionGenerationError("Projection source tombstone is invalid.")

    @property
    def key(self) -> tuple[str, str]:
        return self.source_id, self.facet_declaration_digest


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionBaseInheritance:
    """Inert receipt for one exact logical inheritance, without vector payloads.

    ``inherited_count`` counts the frozen logical base membership, not the
    currently eligible payloads. Authorized source deletion may erase payloads
    while retaining content-free historical membership identity.

    This is neither a provider completion receipt nor permission to read,
    promote, retry or settle the operation. The caller still owns those checks.
    """

    target_job_id: str
    operation_id: str
    operation_digest: str
    base_generation_digest: str
    inherited_count: int

    def __post_init__(self) -> None:
        try:
            require_journal_identity(self.target_job_id)
            require_journal_identity(self.operation_id)
        except ProjectionJournalError:
            raise ProjectionGenerationError("Projection base inheritance is invalid.") from None
        if (
            any(
                type(value) is not str
                or len(value) != 71
                or not value.startswith("sha256:")
                or any(char not in "0123456789abcdef" for char in value[7:])
                for value in (self.operation_digest, self.base_generation_digest)
            )
            or type(self.inherited_count) is not int
            or not 0 <= self.inherited_count <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
        ):
            raise ProjectionGenerationError("Projection base inheritance is invalid.")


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
    def complete_batch(
        self,
        *,
        job_id: str,
        operation: RelevanceHostProjectionOperation,
        message_sources: tuple[MessageVectorCandidate, ...],
        record_sources: tuple[RecordVectorReference, ...],
        tombstones: tuple[ProjectionSourceTombstone, ...],
        scope: TransactionScope,
    ) -> None:
        """Finish the exact host-sealed APPLY membership in the caller's writer.

        Require its completed journal, exact source versions/facets, and all
        expected positive outputs (at most 64). Apply only the captured removals
        (at most 256), closing the stable source/facet membership rather than
        scanning a corpus. Empty batches still require exact completion custody.
        Do not delete immutable artifacts, promote or advance Core's checkpoint.
        """
        ...

    def inherit_base(
        self,
        *,
        job_id: str,
        base: RelevanceHostProjectionBaseGeneration,
        operation: RelevanceHostProjectionOperation,
        vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
        scope: TransactionScope,
    ) -> ProjectionBaseInheritance:
        """Record exact base membership in constant work in the caller's writer.

        Validate the live SEED reservation, sealed target Job, exact promoted
        base, source family and vector space. Repeating that exact reservation
        returns its same receipt; conflicting or uncertain custody fails closed.
        Reuse immutable artifacts without enumerating or copying base vectors.
        Do not finish the journal, mark publication ready or promote the Job.
        """
        ...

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
