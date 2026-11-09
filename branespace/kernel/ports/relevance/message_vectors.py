"""Selected-storage custody for facets of immutable conversation messages.

This is an internal persistence participant, not a plugin SQL facade or a grant.
The maintenance/query owner supplies current authority and chooses the exact Job.
Publication does not advance a checkpoint, promote a generation or call a model.
"""

import re
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability
from branespace.kernel.ports.substrate.transactions import TransactionScope


class MessageVectorStorageError(ValueError):
    """Content-free failure of exact message/vector custody."""


def require_message_vector_id(value: str) -> None:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise MessageVectorStorageError("Message vector identity is invalid.") from None


@dataclass(frozen=True, slots=True, repr=False)
class MessageLexicalTerm:
    """One bounded hashed unigram/bigram count supplied by the ranking owner."""

    token: str
    count: int

    def __post_init__(self) -> None:
        if (
            type(self.token) is not str
            or re.fullmatch(r"[ub]:[0-9a-f]{24}", self.token) is None
            or type(self.count) is not int
            or not 1 <= self.count <= 32768
        ):
            raise MessageVectorStorageError("Message lexical term is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MessageRasterFacet:
    """Host-sealed material identity; no file bytes or independent source authority.

    The evidence digest commits the canonical artifact version, content and
    representation recipe. The source owner revalidates that proof before
    material/vector release; a digest alone never grants artifact access.
    """

    facet_id: str
    facet_declaration_digest: str
    material_evidence_digest: str

    def __post_init__(self):
        if (
            type(self.facet_id) is not str
            or len(self.facet_id) > 255
            or re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", self.facet_id) is None
            or self.facet_id == "message.text"
            or any(
                type(value) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None
                for value in (self.facet_declaration_digest, self.material_evidence_digest)
            )
        ):
            raise MessageVectorStorageError("Message raster facet is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MessageVector:
    message_id: str
    # The immutable message-body root, including for a derived image facet.
    # Raster material has its separate exact evidence in image_facet.
    content_object_id: ObjectId
    vector_f32le: bytes
    lexical_terms: tuple[MessageLexicalTerm, ...]
    image_facet: MessageRasterFacet | None = None

    def __post_init__(self) -> None:
        require_message_vector_id(self.message_id)
        if (
            type(self.content_object_id) is not ObjectId
            or type(self.vector_f32le) is not bytes
            or not 4 <= len(self.vector_f32le) <= 32_768
            or len(self.vector_f32le) % 4
            or type(self.lexical_terms) is not tuple
            or len(self.lexical_terms) > 2048
            or any(type(item) is not MessageLexicalTerm for item in self.lexical_terms)
            or (
                self.image_facet is not None
                and (type(self.image_facet) is not MessageRasterFacet or self.lexical_terms)
            )
        ):
            raise MessageVectorStorageError("Message vector representation is invalid.")
        tokens = tuple(item.token for item in self.lexical_terms)
        if tokens != tuple(sorted(set(tokens))):
            raise MessageVectorStorageError("Message lexical terms must be unique and ordered.")

    @property
    def key(self):
        return (
            self.message_id,
            "message.text" if self.image_facet is None else self.image_facet.facet_id,
        )


@dataclass(frozen=True, slots=True, repr=False)
class MessageLexicalDocument:
    """Exact eligible message identity and hashed counts, without vector bytes."""

    message_id: str
    content_object_id: ObjectId
    lexical_terms: tuple[MessageLexicalTerm, ...]

    def __post_init__(self):
        require_message_vector_id(self.message_id)
        if (
            type(self.content_object_id) is not ObjectId
            or type(self.lexical_terms) is not tuple
            or len(self.lexical_terms) > 2048
            or any(type(item) is not MessageLexicalTerm for item in self.lexical_terms)
        ):
            raise MessageVectorStorageError("Message lexical document is invalid.")
        tokens = tuple(item.token for item in self.lexical_terms)
        if tokens != tuple(sorted(set(tokens))):
            raise MessageVectorStorageError("Message lexical terms must be unique and ordered.")


@dataclass(frozen=True, slots=True, repr=False)
class MessageVectorSearch:
    """Internal native nomination, pinned by the already-authorized query owner.

    The generation is an exact promoted snapshot, not authority to query it.
    Results carry no universal score; the ranking owner still reranks candidates.
    """

    generation: RelevanceHostProjectionBaseGeneration
    authorization_digest: str
    vector_space: ModelEmbeddingVectorSpace
    query_f32le: bytes
    limit: int = 64

    def __post_init__(self):
        if (
            type(self.generation) is not RelevanceHostProjectionBaseGeneration
            or type(self.authorization_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.authorization_digest) is None
            or type(self.vector_space) is not ModelEmbeddingVectorSpace
            or type(self.query_f32le) is not bytes
            or len(self.query_f32le) != self.vector_space.dimensions * 4
            or type(self.limit) is not int
            or not 1 <= self.limit <= 2048
        ):
            raise MessageVectorStorageError("Native message vector search is invalid.")


@dataclass(frozen=True, slots=True)
class MessageVectorCandidate:
    message_id: str
    content_object_id: ObjectId
    image_facet: MessageRasterFacet | None = None

    def __post_init__(self):
        require_message_vector_id(self.message_id)
        if type(self.content_object_id) is not ObjectId or (
            self.image_facet is not None and type(self.image_facet) is not MessageRasterFacet
        ):
            raise MessageVectorStorageError("Native message vector candidate is invalid.")

    @property
    def key(self):
        return (
            self.message_id,
            "message.text" if self.image_facet is None else self.image_facet.facet_id,
        )


class MessageVectorStore(Protocol):
    def native_index_capabilities(self) -> tuple[NativeVectorIndexCapability, ...]:
        """Read bounded admitted native index profiles in the caller's snapshot.

        Empty means no admitted native ANN profile; it does not authorize a
        fallback scan. This reads neither content nor vectors, invokes no model,
        resolves no operator credential and provisions no schema. Facts do not
        replace exact Job/index validation during preparation or search.
        """
        ...

    def count(self, *, job_id: str) -> int:
        """Count currently eligible stored message facets in the caller's snapshot.

        This performs no vector/material reads and grants no query authority.
        A generation with no retained vectors has count zero.
        """
        ...

    def read_candidates(
        self,
        *,
        job_id: str,
        vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
        candidates: tuple[MessageVectorCandidate, ...],
    ) -> tuple[MessageVector, ...]:
        """Hydrate at most 32 exact candidate references in the caller's snapshot.

        Preserve request order and exact content/vector-space identity. Missing
        or no-longer-eligible sources are omitted; a conflicting content identity
        fails. Return original float32 bytes and lexical counts, never source
        bodies. This internal read confers no query, source or model authority.
        It does not enumerate the corpus, call a model, issue DDL or promote a
        generation.
        """
        ...

    def search_native(self, request: MessageVectorSearch) -> tuple[MessageVectorCandidate, ...]:
        """Nominate at most 2,048 current source references in one coherent snapshot.

        Require the exact current Core-promoted generation, ready publication,
        exact space and completed admitted native index. Unsupported adapters or
        changed/missing indexes fail explicitly; no scan, provisioning or model
        call is a fallback. The query owner retains source/grant/freshness checks
        and result release. This internal port is never given directly to plugins.
        """
        ...

    def publish(
        self,
        *,
        job_id: str,
        vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
        vectors: tuple[MessageVector, ...],
        scope: TransactionScope,
    ) -> None:
        """Atomically retain up to 32 exact vectors in the caller's writer.

        The Job must own this message corpus and exact vector space. Repeating
        identical vectors and lexical terms is idempotent; a changed descriptor,
        body, vector or term set is an error. The ranking owner computes the
        terms; storage does not tokenize text or choose the ranking formula.
        A caught failure leaves none of this batch's rows behind.
        """
        ...

    def read_lexical_page(
        self, *, job_id: str, after_message_id: str | None = None, limit: int = 32
    ) -> tuple[MessageLexicalDocument, ...]:
        """Read eligible identities and hashed terms in the caller's snapshot.

        The same exact generation/source/content constraints as vector reads
        apply. No vectors, source bodies, model effects or ranking are involved.
        """
        ...

    def read_page(
        self, *, job_id: str, after_message_id: str | None = None, limit: int = 32
    ) -> tuple[MessageVector, ...]:
        """Read a bounded page under the caller's coherent storage snapshot.

        Only currently eligible text facets are returned, in message-ID
        order. This storage read is not ANN, query authorization or promotion
        evidence; the owning workflow must still validate those boundaries.
        """
        ...

    def read_facet_page(
        self, *, job_id: str, after: tuple[str, str] | None = None, limit: int = 32
    ) -> tuple[MessageVector, ...]:
        """Read text and raster facets ordered by (message ID, facet ID).

        Image evidence is exact persisted material identity, not authority.
        The source owner must revalidate the canonical artifact graph before
        vector disclosure and again before releasing any resulting claim.
        """
        ...
