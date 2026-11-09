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


class NativeVectorLayoutOutcomeUnknown(NativeVectorLayoutUnavailable):
    """Retained DDL intent lacks completion proof; absence never authorizes replay."""


class NativeVectorLayoutPreconditionUnavailable(NativeVectorLayoutUnavailable):
    """A prerequisite failed before this step's DDL intent; prior effects remain intact."""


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
    """Exact generation binding retired; original effect remains uncertain.

    Reusable shared serving tables/indexes and their construction facts may
    remain. This receipt does not attest physical object absence or resolve
    any earlier uncertain embedding or database operation.
    """

    job_id: str
    request_digest: str
    completion_event_id: str


@dataclass(frozen=True, slots=True)
class NativeVectorRetirementInspection:
    """Exact generation binding facts, not shared physical object existence.

    A false binding_present means this Job no longer owns its private slot
    binding. It does not mean the reusable slot/table/index has been dropped.
    Inspection or absence never authorizes another retirement or DDL action.
    """

    job_id: str
    request_digest: str
    binding_present: bool
    intent_event_id: str | None = None
    completion_event_id: str | None = None

    def __post_init__(self):
        ProjectionRetirementRecord(self.job_id, self.request_digest)
        if type(self.binding_present) is not bool or (
            self.completion_event_id is not None and self.intent_event_id is None
        ):
            raise ValueError("Native cleanup inspection is invalid.")
        for event_id in (self.intent_event_id, self.completion_event_id):
            if event_id is not None and (
                type(event_id) is not str or str(UUID(event_id)) != event_id
            ):
                raise ValueError("Native cleanup event identity is invalid.")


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

    def retire_message_binding(
        self, request: ProjectionRetirementRecord, *, reconcile_only: bool = False
    ) -> NativeVectorRetirementReceipt | None:
        """Revoke one canonically abandoned generation's private serving binding.

        Take exclusive custody, clear only its private serving rows/binding and
        retain reusable shared objects plus original construction evidence.
        Preserve current/base bindings and immutable artifact custody, subject
        to authorized source deletion. The original operation stays uncertain.
        None means no native binding/preparation custody exists for this Job.
        A lost response reconciles retained exact intent; reconcile_only cannot
        start or repeat a mutation. Shared physical object retirement is separate.
        """
        ...

    def inspect_message_retirement(
        self, request: ProjectionRetirementRecord
    ) -> NativeVectorRetirementInspection | None:
        """Read exact binding custody without changing journals or shared objects."""
        ...

    def list_pending_message_retirements(
        self, *, after_job_id: str = "", limit: int = 100
    ) -> tuple[ProjectionRetirementRecord, ...]:
        """Bounded startup inventory of canonically retired, unfinished native cleanup."""
        ...
