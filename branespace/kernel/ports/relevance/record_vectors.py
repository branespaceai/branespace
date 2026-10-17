"""Selected-store vectors for canonical record versions and declared facets.

The selected adapter owns persistence and source integrity. These operations
neither grant private access nor call a model, advance a Job or select ranking.
"""

import re
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorStorageError,
    require_message_vector_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


@dataclass(frozen=True, slots=True, repr=False)
class RecordVectorReference:
    record_id: str
    version_id: str
    content_object_id: ObjectId
    facet_id: str
    facet_declaration_digest: str

    def __post_init__(self):
        require_message_vector_id(self.record_id)
        require_message_vector_id(self.version_id)
        if (
            self.record_id == self.version_id
            or type(self.content_object_id) is not ObjectId
            or type(self.facet_id) is not str
            or re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", self.facet_id) is None
            or type(self.facet_declaration_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.facet_declaration_digest) is None
        ):
            raise MessageVectorStorageError("Record vector reference is invalid.")

    @property
    def key(self):
        return self.version_id, self.facet_declaration_digest


@dataclass(frozen=True, slots=True, repr=False)
class RecordVector:
    source: RecordVectorReference
    vector_f32le: bytes
    lexical_terms: tuple[MessageLexicalTerm, ...]

    def __post_init__(self):
        if (
            type(self.source) is not RecordVectorReference
            or type(self.vector_f32le) is not bytes
            or not 4 <= len(self.vector_f32le) <= 32768
            or len(self.vector_f32le) % 4
            or type(self.lexical_terms) is not tuple
            or len(self.lexical_terms) > 2048
            or any(type(item) is not MessageLexicalTerm for item in self.lexical_terms)
        ):
            raise MessageVectorStorageError("Record vector representation is invalid.")
        tokens = tuple(item.token for item in self.lexical_terms)
        if tokens != tuple(sorted(set(tokens))):
            raise MessageVectorStorageError("Record lexical terms must be unique and ordered.")


class RecordVectorStore(Protocol):
    def publish(
        self,
        *,
        job_id: str,
        vector_space: ModelEmbeddingVectorSpace,
        vectors: tuple[RecordVector, ...],
        scope: TransactionScope,
    ) -> None:
        """Publish at most 32 exact current record/facet vectors atomically.

        Require the active Job's source plugin, declared facet and exact space.
        Current active versions and content references must match. Identical
        writes are idempotent; changed bytes or terms fail. A caught failure
        leaves none of this batch's changes, including descriptor rows, behind.
        """
        ...

    def count(self, *, job_id: str) -> int:
        """Count only current active source versions in a coherent snapshot."""
        ...

    def read_page(
        self,
        *,
        job_id: str,
        after: tuple[str, str] | None = None,
        limit: int = 32,
    ) -> tuple[RecordVector, ...]:
        """Read original values in (version ID, facet digest) order.

        A page contains at most 32 vectors; it is not ANN or query authority.
        Replaced/tombstoned versions are excluded without deleting history.
        """
        ...
