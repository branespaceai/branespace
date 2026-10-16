"""Selected-storage custody for text vectors of immutable conversation messages.

This is an internal persistence participant, not a plugin SQL facade or a grant.
The maintenance/query owner supplies current authority and chooses the exact Job.
Publication does not advance a checkpoint, promote a generation or call a model.
"""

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
class MessageVector:
    message_id: str
    content_object_id: ObjectId
    vector_f32le: bytes

    def __post_init__(self) -> None:
        require_message_vector_id(self.message_id)
        if (
            type(self.content_object_id) is not ObjectId
            or type(self.vector_f32le) is not bytes
            or not 4 <= len(self.vector_f32le) <= 32_768
            or len(self.vector_f32le) % 4
        ):
            raise MessageVectorStorageError("Message vector representation is invalid.")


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
        identical bytes is idempotent; a changed descriptor, body or vector is
        an error. A caught failure leaves none of this batch's rows behind.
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
