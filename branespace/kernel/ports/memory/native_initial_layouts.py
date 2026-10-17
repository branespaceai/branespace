"""Closed initial Memory layout preparation under a captured Observe intent."""

from dataclasses import dataclass
from uuid import UUID

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryObservationIdentity,
)


@dataclass(frozen=True, slots=True)
class MemoryInitialVectorLayoutRequest:
    operation_id: str
    intent_event_id: str
    owner: MemoryCorpusOwner
    observation: MemoryObservationIdentity
    generation: MemoryCorpusGeneration

    def __post_init__(self):
        try:
            valid = all(
                type(v) is str and str(UUID(v)) == v
                for v in (self.operation_id, self.intent_event_id)
            )
        except ValueError, TypeError, AttributeError:
            valid = False
        if (
            not valid
            or type(self.owner) is not MemoryCorpusOwner
            or type(self.observation) is not MemoryObservationIdentity
            or type(self.generation) is not MemoryCorpusGeneration
        ):
            raise CoreStorageUnavailable("Initial Memory layout request is invalid.")


@dataclass(frozen=True, slots=True)
class MemoryInitialVectorLayoutReceipt:
    operation_id: str
    request_digest: str
    completion_event_id: str
