"""Selected-store Memory transactions without SQL, paths or owner selection.

The host captures the plugin, Memory scope, observation, exclusion and active
vector generation. These values do not confer authority. Retention, ranking and
model use remain plugin behavior under the existing capability contracts.
"""

from branespace.kernel.ports.memory.corpus_context import (
    MemoryCorpusContext,
    MemoryCorpusGeneration,
    MemoryCorpusSnapshot,
    MemoryCorpusTransaction,
    MemoryCorpusUnavailable,
    MemoryNativeSearchProfile,
    MemoryObservationReceipt,
    MemoryRecallCandidate,
    MemoryRetainedItem,
    ModelEmbeddingVectorSpace,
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
