"""Selected-store Memory transactions without SQL, paths or owner selection.

The host captures the plugin, Memory scope, observation, exclusion and active
vector generation. These values do not confer authority. Retention, ranking and
model use remain plugin behavior under the existing capability contracts.
"""

from collections.abc import Callable
from typing import Protocol, TypeVar

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusSnapshot,
    MemoryNativeSearchProfile,
    MemoryObservationReceipt,
    MemoryRecallCandidate,
    MemoryRetainedItem,
)

__all__ = (
    "MemoryCorpusGeneration",
    "MemoryCorpusSnapshot",
    "MemoryNativeSearchProfile",
    "MemoryObservationReceipt",
    "MemoryRecallCandidate",
    "MemoryRetainedItem",
    "ModelEmbeddingVectorSpace",
    "MemoryCorpusUnavailable",
    "MemoryCorpusTransaction",
    "MemoryCorpusContext",
)

_Result = TypeVar("_Result")


class MemoryCorpusUnavailable(RuntimeError):
    """The captured operation cannot use its selected-store corpus."""


class MemoryCorpusTransaction(Protocol):
    """A synchronous callback-lifetime view of one admitted Memory scope."""

    def snapshot(self) -> MemoryCorpusSnapshot: ...

    def observation(self) -> MemoryObservationReceipt | None: ...

    def reserve(self) -> MemoryObservationReceipt: ...

    def decline(self) -> MemoryObservationReceipt: ...

    def retain(
        self, *, generation: MemoryCorpusGeneration, items: tuple[MemoryRetainedItem, ...]
    ) -> MemoryObservationReceipt: ...

    def retain_new(
        self,
        *,
        generation: MemoryCorpusGeneration,
        items: tuple[MemoryRetainedItem, ...],
        equivalent_wordings: tuple[tuple[str, ...], ...],
    ) -> MemoryObservationReceipt: ...

    def read_page(
        self, *, after: tuple[int, str] | None = None, limit: int = 8
    ) -> tuple[MemoryRecallCandidate, ...]: ...

    def native_search_profile(self) -> MemoryNativeSearchProfile | None: ...

    def search_native(
        self, *, profile: MemoryNativeSearchProfile, query_f32le: bytes, limit: int = 32
    ) -> tuple[MemoryRecallCandidate, ...]: ...


class MemoryCorpusContext(Protocol):
    def with_transaction(self, work: Callable[[MemoryCorpusTransaction], _Result]) -> _Result: ...
