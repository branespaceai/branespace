"""Closed host maintenance port; feature providers receive no DDL authority.

Preparation is an explicit maintenance-Job operation, never a query side effect.
It creates only storage for the exact captured embedding space. A prepared layout
is not an ANN index, a publication receipt, or permission to promote a generation.
"""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class NativeVectorLayoutUnavailable(CoreStorageUnavailable):
    """The exact layout requires inspection or is unsupported; never fall back."""


@dataclass(frozen=True, slots=True)
class NativeVectorLayoutRequest:
    job_id: str
    authorization_digest: str
    acquisition_generation: int
    vector_space: ModelEmbeddingVectorSpace

    def __post_init__(self):
        try:
            valid_id = type(self.job_id) is str and str(UUID(self.job_id)) == self.job_id
        except ValueError, TypeError, AttributeError:
            valid_id = False
        if (
            not valid_id
            or type(self.authorization_digest) is not str
            or len(self.authorization_digest) != 71
            or not self.authorization_digest.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in self.authorization_digest[7:])
            or type(self.acquisition_generation) is not int
            or not 1 <= self.acquisition_generation < 2**53
            or type(self.vector_space) is not ModelEmbeddingVectorSpace
        ):
            raise NativeVectorLayoutUnavailable("Native vector preparation request is invalid.")


@dataclass(frozen=True, slots=True)
class NativeVectorLayoutReceipt:
    job_id: str
    request_digest: str
    completion_event_id: str


@dataclass(frozen=True, slots=True)
class NativeVectorIndexReceipt:
    """Physical index construction only; neither corpus readiness nor promotion."""

    job_id: str
    request_digest: str
    completion_event_id: str


class NativeVectorLayoutProvisioner(Protocol):
    """Captured selected adapter/operator, invoked by the host's maintenance owner.

    An interrupted operation reconciles retained intent and exact native facts.
    Absence after an entered DDL step does not authorize automatic replay.
    """

    def prepare_message_layout(
        self, request: NativeVectorLayoutRequest
    ) -> NativeVectorLayoutReceipt: ...

    def build_message_index(self, request: NativeVectorLayoutRequest) -> NativeVectorIndexReceipt:
        """Build/reconcile the exact admitted index on an already prepared layout.

        The host owns the maintenance Job and its generation. This method calls
        no embedding provider and does not publish a generation or mark it ready.
        Lost DDL acknowledgement retains intent for exact native reconciliation.
        """
        ...
