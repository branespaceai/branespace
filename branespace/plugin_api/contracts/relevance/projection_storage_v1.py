"""Scoped projection persistence; implementations expose neither SQL nor sessions.

The host binds one exact maintenance operation and its admitted source batch.
These operations grant no model, source, DDL, checkpoint or promotion authority.
The provider retains its workflow and authors its validated receipt.
"""

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import SemanticFacetDeclaration
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalDocument,
    MessageLexicalTerm,
    MessageRasterFacet,
    MessageVector,
    MessageVectorCandidate,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionBaseInheritance,
    ProjectionGenerationRecord,
    ProjectionPublicationState,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
    ProjectionOperationState,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector, RecordVectorReference

_Result = TypeVar("_Result")


def projection_request_digest(payload: Mapping[str, Any]) -> str:
    """Hash an exact worker request with ``branespace.canonical_json.v1``.

    This pure encoding helper grants no storage or execution authority. Request
    validation and comparison with the host's captured binding remain required.
    """
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


class ProjectionStorageUnavailable(RuntimeError):
    """The captured operation cannot access its selected-database state."""


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionStorageBinding:
    """Inert captured coordinates; these facts confer no storage authority."""

    job_id: str
    operation: RelevanceHostProjectionOperation
    request_digest: str
    phase: Literal["execute", "recover_receipt", "abandon_generation"]
    message_sources: tuple[MessageVectorCandidate, ...]
    record_sources: tuple[RecordVectorReference, ...] = ()
    source_kind: Literal["message", "record"] = "message"


class ProjectionStateTransaction(Protocol):
    """A callback-lifetime view of only the captured Job's persistence."""

    def operation(self) -> ProjectionOperationRecord | None: ...

    def operation_page(
        self, *, after_operation_id: str | None = None, limit: int = 64
    ) -> tuple[ProjectionOperationRecord, ...]: ...

    def generation(self) -> ProjectionGenerationRecord | None: ...

    def retirement(self) -> ProjectionRetirementRecord | None:
        """Read the captured Job's content-free retirement receipt custody."""
        ...

    def retire_generation(self) -> ProjectionRetirementRecord:
        """Retire only the host-captured frozen Job and exact recovery request.

        Available only under explicit retirement authority; lookup-only contexts
        cannot write. Preserves uncertain operation history and promoted bases.
        """
        ...

    def vector_count(self) -> int: ...

    def inherit_base(self) -> ProjectionBaseInheritance:
        """Inherit the exact host-captured published base without copying vectors.

        Available only in its reserved SEED writer. The inert receipt identifies
        that exact operation and base; it grants no query or completion authority.
        Callers cannot choose another base, storage namespace or physical slot.
        """
        ...

    def no_entry_confirmed(self) -> bool:
        """Host-attested live child non-entry, scoped to this recovery only."""
        return False

    def save_operation(
        self, record: ProjectionOperationRecord, *, previous: ProjectionOperationRecord | None
    ) -> ProjectionOperationRecord: ...

    def save_generation(
        self, record: ProjectionGenerationRecord, *, previous: ProjectionGenerationRecord | None
    ) -> ProjectionGenerationRecord: ...

    def publish_vectors(
        self, vectors: tuple[MessageVector, ...] | tuple[RecordVector, ...]
    ) -> None:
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


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionQueryGeneration:
    """Captured publication facts, not permission to read or promote a generation."""

    promoted: RelevanceHostProjectionBaseGeneration
    ranking: RelevanceHostProjectionRankingDescriptor
    facets: RelevanceHostProjectionFacetSet
    base: RelevanceHostProjectionBaseGeneration | None
    publication: ProjectionGenerationRecord
    source_authority_id: str
    target_authority_id: str
    authority_binding_digest: str
    source_plugin_id: str
    corpus_id: str
    provider_id: str
    provider_runtime_artifact_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    semantic_facets: tuple[SemanticFacetDeclaration, ...] = ()


class MessageProjectionQuerySnapshot(Protocol):
    """Read-only callback view of one already-authorized message generation."""

    def generation(self) -> ProjectionQueryGeneration: ...

    def vector_count(self) -> int: ...

    def lexical_revision(self) -> str:
        """Fresh selected history, generation, source revision and eligible count.

        Only a derived-cache key, never authority. Rechecking still requires a
        live authorized snapshot; source change-back also changes this key.
        """
        ...

    def lexical_documents(
        self, *, after_message_id: str | None = None
    ) -> tuple[MessageLexicalDocument, ...]:
        """At most 32 eligible identities and term counts; no vector bytes.

        The current whole-corpus lexical profile retains the 4,096-item bound.
        """
        ...

    def native_candidates(
        self, *, query_f32le: bytes, limit: int = 64
    ) -> tuple[MessageVectorCandidate, ...]:
        """Nominate up to 2,048 exact references in the captured generation.

        The host supplies generation, space and authorization; callers cannot
        select a database, index or Job. Requires its completed native index.
        Missing/unsupported indexes fail without provisioning or a scan fallback.
        These are nominations, not ranking scores or independent authority.
        """
        ...

    def candidate_vectors(
        self, candidates: tuple[MessageVectorCandidate, ...]
    ) -> tuple[MessageVector, ...]:
        """Hydrate at most 32 unique exact references in this same generation.

        Preserve input order; omit sources no longer eligible in this snapshot.
        Conflicting content identity fails. Returns original float32 values and
        lexical term counts for provider-owned ranking, never source bodies.
        """
        ...

    def vectors(self, *, after_message_id: str | None = None) -> tuple[MessageVector, ...]:
        """At most 32 eligible vectors, within the bounded exact-read profile.

        Sources, versions, generation and space remain database-enforced facts.
        This profile rejects corpora above 4,096 entries instead of scanning
        without a bound. Native nomination is a separate adapter operation.
        """
        ...

    def vector_facets(self, *, after: tuple[str, str] | None = None) -> tuple[MessageVector, ...]:
        """At most 32 current text/raster facets in exact composite-key order.

        The host validates current source ownership and exact artifact material
        evidence before release. The same 4,096-facet exact-read bound applies.
        """
        ...


class MessageProjectionQueryStorage(Protocol):
    def with_snapshot(self, work: Callable[[MessageProjectionQuerySnapshot], _Result]) -> _Result:
        """One coherent selected-store read; callbacks expose no SQL or writer."""
        ...


class RecordProjectionQuerySnapshot(Protocol):
    """Read-only callback view of one authorized canonical record generation."""

    def generation(self) -> ProjectionQueryGeneration: ...

    def vector_count(self) -> int: ...

    def record_vectors(self, *, after: tuple[str, str] | None = None) -> tuple[RecordVector, ...]:
        """At most 32 current, owned record/facet values, ordered by source key.

        This exact-read profile is bounded to 4,096 entries. It grants no DDL,
        source-body access or native ANN, and rejects an unsupported corpus.
        """
        ...


class RecordProjectionQueryStorage(Protocol):
    def with_snapshot(self, work: Callable[[RecordProjectionQuerySnapshot], _Result]) -> _Result:
        """One coherent selected-store read; callbacks expose no SQL or writer."""
        ...


__all__ = (
    "NativeVectorIndexCapability",
    "MessageProjectionQuerySnapshot",
    "MessageProjectionQueryStorage",
    "ProjectionQueryGeneration",
    "MessageLexicalDocument",
    "MessageLexicalTerm",
    "MessageRasterFacet",
    "MessageVector",
    "MessageVectorCandidate",
    "RecordProjectionQuerySnapshot",
    "RecordProjectionQueryStorage",
    "RecordVector",
    "RecordVectorReference",
    "ProjectionGenerationRecord",
    "ProjectionOperationRecord",
    "ProjectionOperationState",
    "ProjectionPublicationState",
    "ProjectionRetirementRecord",
    "ProjectionStateStorage",
    "ProjectionBaseInheritance",
    "ProjectionStateTransaction",
    "ProjectionStorageBinding",
    "ProjectionStorageUnavailable",
    "projection_request_digest",
)
