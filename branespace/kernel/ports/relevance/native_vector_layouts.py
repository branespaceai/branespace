"""Closed host maintenance port; feature providers receive no DDL authority.

Preparation is an explicit maintenance-Job operation, never a query side effect.
It creates only storage for the exact captured embedding space. A prepared layout
is not an ANN index, a publication receipt, or permission to promote a generation.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionFacetSet,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord


class NativeVectorLayoutUnavailable(CoreStorageUnavailable):
    """The exact layout requires inspection or is unsupported; never fall back."""


def supports_message_text_layout(facets: RelevanceHostProjectionFacetSet) -> bool:
    """Text spaces select text even when the source also declares image facets.

    Known image declarations produce tombstones in text-only maintenance.
    This predicate does not admit image vectors or unknown source declarations.
    """
    return (
        type(facets) is RelevanceHostProjectionFacetSet
        and facets.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID
        and "message.text" in {item.facet_id for item in facets.declarations}
        and {item.facet_id for item in facets.declarations}
        <= {"message.text", *(f"message.generated_image_{position}" for position in range(1, 5))}
    )


@dataclass(frozen=True, slots=True)
class NativeVectorIndexCapability:
    """Inert admitted index facts; no object, credential or operation authority.

    The selected adapter supplies these through a coherent read. Availability
    does not prove that an index exists or that a future build will succeed.
    """

    index_kind_id: str
    index_kind_digest: str
    algorithm: str
    representation: str
    metric: str
    normalization: str
    minimum_dimensions: int
    maximum_dimensions: int

    def __post_init__(self):
        if (
            any(
                type(value) is not str or re.fullmatch(r"[a-z][a-z0-9._-]{0,127}", value) is None
                for value in (self.index_kind_id, self.algorithm)
            )
            or type(self.index_kind_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.index_kind_digest) is None
            or any(
                type(value) is not str
                for value in (self.representation, self.metric, self.normalization)
            )
            or self.representation != "float32"
            or self.metric != "cosine"
            or self.normalization != "unit_l2"
            or type(self.minimum_dimensions) is not int
            or type(self.maximum_dimensions) is not int
            or not 1 <= self.minimum_dimensions <= self.maximum_dimensions <= 8192
        ):
            raise NativeVectorLayoutUnavailable("Native vector index capability is invalid.")

    @property
    def payload(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_payload(cls, value):
        if not isinstance(value, Mapping) or set(value) != set(cls.__dataclass_fields__):
            raise NativeVectorLayoutUnavailable("Native vector index capability is invalid.")
        return cls(**value)

    def supports(self, space):
        return (
            type(space) is ModelEmbeddingVectorSpace
            and self.minimum_dimensions <= space.dimensions <= self.maximum_dimensions
            and space.payload["distance_metric"] == self.metric
            and space.payload["normalization"] == self.normalization
        )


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


@dataclass(frozen=True, slots=True)
class NativeVectorRetirementReceipt:
    """Physical cleanup after canonical retirement; original effect stays uncertain."""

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

    def retire_message_layout(
        self, request: ProjectionRetirementRecord
    ) -> NativeVectorRetirementReceipt | None:
        """Remove only an exact, canonically abandoned unpublished generation.

        None means the adapter never retained native preparation intent. A lost
        response reconciles existing retirement intent; it never repeats DDL.
        """
        ...
