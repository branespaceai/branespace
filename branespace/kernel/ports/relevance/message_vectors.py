"""Selected-storage custody for text vectors of immutable conversation messages.

This is an internal persistence participant, not a plugin SQL facade or a grant.
The maintenance/query owner supplies current authority and chooses the exact Job.
Publication does not advance a checkpoint, promote a generation or call a model.
"""

import re
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.objects import ObjectId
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
class MessageVector:
    message_id: str
    content_object_id: ObjectId
    vector_f32le: bytes
    lexical_terms: tuple[MessageLexicalTerm, ...]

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
        ):
            raise MessageVectorStorageError("Message vector representation is invalid.")
        tokens = tuple(item.token for item in self.lexical_terms)
        if tokens != tuple(sorted(set(tokens))):
            raise MessageVectorStorageError("Message lexical terms must be unique and ordered.")


class MessageVectorStore(Protocol):
    def publish(
        self,
        *,
        job_id: str,
        vector_space: ModelEmbeddingVectorSpace,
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

    def read_page(
        self, *, job_id: str, after_message_id: str | None = None, limit: int = 32
    ) -> tuple[MessageVector, ...]:
        """Read a bounded page under the caller's coherent storage snapshot.

        Only currently eligible source messages are returned, in message-ID
        order. This storage read is not ANN, query authorization or promotion
        evidence; the owning workflow must still validate those boundaries.
        """
        ...
