"""Application-owned values for host-local relevance projection maintenance."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
    RelevanceProjectionWorkerRuntimeFacet,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionDefinitionReview
from branespace.app.services.models.embedding.bound_invocations import (
    _PresealedModelEmbeddingChild,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.plugin_settings import (
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_plugin_version,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelMultimodalProjectionAuthorityScope,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import ActivatedRelevanceSource, SealedRelevanceRoute
from .planner_protocol import RelevanceHostProjectionEmbeddingTarget

if TYPE_CHECKING:
    from ..persistence.projections import ProjectionStorageSession
    from ..sources.compatibility import RelevancePromotedSourceCompatibility
    from .authorization import MaintenanceAuthorizationRead

RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID = (
    "relevance.projection.host_local.worker.request.v1"
)
RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID = (
    "relevance.projection.host_local.provider_receipt.v1"
)
RELEVANCE_HOST_PROJECTION_PROVIDER_RECOVERY_OUTCOME_SCHEMA_ID = (
    "relevance.projection.host_local.provider_recovery_outcome.v1"
)
RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection_batch_digest.v1"
)
RELEVANCE_HOST_PROJECTION_ACTOR_ID = "ai.branespace.core.relevance"

MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS = 64
MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES = 256
MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES = 1_048_576
MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS = 8


class RelevanceHostProjectionMaintenanceUnavailable(RuntimeError):
    """Raised when an exact maintenance fact or durable operation is unavailable."""


class ProjectionReadAdmissionBusy(RelevanceHostProjectionMaintenanceUnavailable):
    """Selected storage could not admit the host's projection read."""


class RelevanceMaterialIneligible(RelevanceHostProjectionMaintenanceUnavailable):
    """A positively observed source is ineligible; not a storage/read failure."""


class RelevanceFrozenProjectionObserved(RelevanceHostProjectionMaintenanceUnavailable):
    """A content-free scheduling hint; the worker must read the exact Job again."""

    def __init__(self, job_id: str):
        super().__init__("relevance maintenance requires exact recovery")
        self.job_id = job_id


class RelevanceHostProjectionSourceAdvanced(RelevanceHostProjectionMaintenanceUnavailable):
    """Only a read-only plan was overtaken by a committed source mutation."""


@dataclass(frozen=True, slots=True)
class RelevanceSettingsReview:
    """Release coordinates only; never settings values or provider credentials."""

    plugin_id: str
    saved_version: str
    current_version: str

    def __post_init__(self) -> None:
        validate_plugin_settings_plugin_id(self.plugin_id)
        validate_plugin_settings_plugin_version(self.saved_version)
        validate_plugin_settings_plugin_version(self.current_version)


class RelevanceSettingsReviewNeeded(RelevanceHostProjectionMaintenanceUnavailable):
    def __init__(self, review: RelevanceSettingsReview) -> None:
        super().__init__("Saved relevance settings require review for the active plugin release.")
        self.review = review


class RelevanceConnectionReviewNeeded(RelevanceHostProjectionMaintenanceUnavailable):
    def __init__(self, review: ConnectionDefinitionReview) -> None:
        super().__init__("The selected embedding connection needs review.")
        self.review = review


class RelevanceReindexConflict(RelevanceHostProjectionMaintenanceUnavailable):
    """The displayed target/job changed; a new review is required."""


class RelevanceHostProjectionRouteDrifted(RelevanceHostProjectionMaintenanceUnavailable):
    """Raised when a previously authorized route can be proven no longer current."""


class RelevanceHostProjectionPermissionUnavailable(RelevanceHostProjectionMaintenanceUnavailable):
    """Raised when persisted maintenance authority cannot be read exactly."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceEmbeddingPermission:
    """Content-free model prerequisite derived from the exact selected binding."""

    caller_plugin_id: str
    authority_scope: ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope
    binding_digest: str
    compatible_promoted_generation: RelevanceHostProjectionBaseGeneration | None = None

    def __post_init__(self) -> None:
        validate_plugin_settings_plugin_id(self.caller_plugin_id)
        if (
            type(self.authority_scope)
            not in (
                ModelEmbeddingAuthorityScope,
                ModelMultimodalProjectionAuthorityScope,
            )
            or not _is_digest(self.binding_digest)
            or (
                self.compatible_promoted_generation is not None
                and type(self.compatible_promoted_generation)
                is not RelevanceHostProjectionBaseGeneration
            )
        ):
            raise ValueError("relevance embedding permission is invalid")


class RelevanceEmbeddingPermissionNeeded(RelevanceHostProjectionMaintenanceUnavailable):
    def __init__(self, permission: RelevanceEmbeddingPermission) -> None:
        super().__init__("The selected embedding model needs separate authorization.")
        self.permission = permission


class RelevanceHostProjectionMaintenanceState(StrEnum):
    IDLE = "idle"
    CREATED = "created"
    COALESCED = "coalesced"
    SEEDED = "seeded"
    APPLIED = "applied"
    FINALIZED = "finalized"
    PROMOTION_RESERVED = "promotion_reserved"
    PROMOTED = "promoted"
    RECOVERED = "recovered"
    INVALIDATED = "invalidated"
    OUTCOME_UNKNOWN = "outcome_unknown"
    RETRY = "retry"


@dataclass(frozen=True, slots=True)
class RelevanceHostProjectionMaintenanceAttempt:
    state: RelevanceHostProjectionMaintenanceState
    reason_code: str
    job_id: str | None = None
    more_work: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.state) is not RelevanceHostProjectionMaintenanceState
            or type(self.reason_code) is not str
            or not self.reason_code
            or self.reason_code != self.reason_code.strip()
            or (self.job_id is not None and (type(self.job_id) is not str or not self.job_id))
            or type(self.more_work) is not bool
        ):
            raise ValueError("relevance maintenance attempt is invalid")


@dataclass(frozen=True, slots=True)
class RelevanceHostProjectionReconciliation:
    created: int
    coalesced: int
    unavailable: int

    def __post_init__(self) -> None:
        if any(
            type(value) is not int or value < 0
            for value in (self.created, self.coalesced, self.unavailable)
        ):
            raise ValueError("relevance maintenance reconciliation is invalid")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionProviderPlan:
    """Host-selected provider release, ranking, and presealed embedding child."""

    activated_provider: ActivatedPluginManifest
    ranking_descriptor: RelevanceHostProjectionRankingDescriptor
    embedding_target_digest: str
    embedding_binding_digest: str
    document_embedding_child: _PresealedModelEmbeddingChild = field(repr=False)
    compatible_promoted_generation: RelevanceHostProjectionBaseGeneration | None = None
    promoted_source_compatibility: RelevancePromotedSourceCompatibility | None = field(
        default=None, repr=False
    )

    def __post_init__(self) -> None:
        if (
            type(self.activated_provider) is not ActivatedPluginManifest
            or type(self.ranking_descriptor) is not RelevanceHostProjectionRankingDescriptor
            or not _is_digest(self.embedding_target_digest)
            or not _is_digest(self.embedding_binding_digest)
            or type(self.document_embedding_child) is not _PresealedModelEmbeddingChild
            or self.document_embedding_child.purpose != MODEL_EMBED_DOCUMENT_PURPOSE
            or self.document_embedding_child.binding.digest != self.embedding_binding_digest
            or not _source_compatibility_is_valid(
                self.compatible_promoted_generation, self.promoted_source_compatibility
            )
            or (
                self.compatible_promoted_generation is not None
                and (
                    type(self.compatible_promoted_generation)
                    is not RelevanceHostProjectionBaseGeneration
                    or self.compatible_promoted_generation.projection_space_digest
                    != self.ranking_descriptor.projection_space_digest
                )
            )
        ):
            raise ValueError("relevance projection provider plan is unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionEmbeddingPreplan:
    """Exact target/binding selected before any canonical source-data read."""

    activated_provider: ActivatedPluginManifest
    planning_key_digest: str
    selection_digest: str
    selected_embedding_target: RelevanceHostProjectionEmbeddingTarget
    document_embedding_child: _PresealedModelEmbeddingChild = field(repr=False)
    compatible_promoted_generation: RelevanceHostProjectionBaseGeneration | None = None
    promoted_source_compatibility: RelevancePromotedSourceCompatibility | None = field(
        default=None, repr=False
    )

    def __post_init__(self) -> None:
        child = self.document_embedding_child
        target = self.selected_embedding_target
        if (
            type(self.activated_provider) is not ActivatedPluginManifest
            or not _is_digest(self.planning_key_digest)
            or not _is_digest(self.selection_digest)
            or type(target) is not RelevanceHostProjectionEmbeddingTarget
            or type(child) is not _PresealedModelEmbeddingChild
            or child.purpose != MODEL_EMBED_DOCUMENT_PURPOSE
            or child.binding.caller_plugin_id != self.activated_provider.plugin_id
            or child.binding.caller_activated_manifest_digest
            != self.activated_provider.manifest_digest
            or child.binding.provider_id != target.provider_id
            or child.binding.provider_plugin_id != target.provider_plugin_id
            or child.binding.provider_activated_manifest_digest != target.provider_manifest_digest
            or child.binding.provider_runtime_artifact_revision
            != target.provider_runtime_artifact_revision
            or child.binding.model_id != target.model_id
            or not _source_compatibility_is_valid(
                self.compatible_promoted_generation, self.promoted_source_compatibility
            )
            or (
                self.compatible_promoted_generation is not None
                and type(self.compatible_promoted_generation)
                is not RelevanceHostProjectionBaseGeneration
            )
            or (
                child.binding.vector_space.payload["provider_artifact_digest"]
                != target.provider_artifact_digest
                and self.compatible_promoted_generation is None
            )
        ):
            raise ValueError("relevance projection embedding preplan is unavailable")

    @property
    def embedding_target_digest(self) -> str:
        return self.selected_embedding_target.digest

    @property
    def embedding_binding_digest(self) -> str:
        return self.document_embedding_child.binding.digest


class RelevanceHostProjectionEmbeddingPreplanResolver(Protocol):
    """A supplied observation permits retained inputs only, never provider calls."""

    def __call__(
        self,
        *,
        source: ActivatedRelevanceSource,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        reuse_record: RelevanceHostProjectionCoordinationRecord | None = None,
        reuse_source_proof: RelevancePromotedSourceCompatibility | None = None,
        configuration: RelevanceHostProjectionPlanningObservation | None = None,
    ) -> RelevanceHostProjectionEmbeddingPreplan | None: ...


def embedding_plan_reuses_promoted_generation(
    record, plan, *, sealed_route, source_coordinate
) -> bool:
    """Match the exact immutable generation covered by host compatibility proof."""
    base = getattr(plan, "compatible_promoted_generation", None)
    if base is None:
        return False
    if not matches_promoted_vector_generation(
        record,
        base_generation=base,
        vector_space_digest=plan.document_embedding_child.binding.vector_space_digest,
    ):
        return False
    if record.maintenance_route_digest == source_coordinate.maintenance_route_digest(sealed_route):
        return True
    proof = getattr(plan, "promoted_source_compatibility", None)
    return (
        proof is not None
        and _source_compatibility_is_valid(base, proof)
        and proof.matches(
            sealed_route=sealed_route, source_coordinate=source_coordinate, promoted_record=record
        )
    )


def _source_compatibility_is_valid(base, proof) -> bool:
    if proof is None:
        return True
    from ..sources.compatibility import RelevancePromotedSourceCompatibility

    return (
        type(base) is RelevanceHostProjectionBaseGeneration
        and type(proof) is RelevancePromotedSourceCompatibility
    )


def matches_promoted_vector_generation(record, *, base_generation, vector_space_digest) -> bool:
    """Validate a retained generation without treating its historical grant as authority."""
    return (
        type(record) is RelevanceHostProjectionCoordinationRecord
        and type(base_generation) is RelevanceHostProjectionBaseGeneration
        and record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED
        and base_generation == record.as_promoted_base_generation()
        and vector_space_digest == record.ranking_descriptor.vector_space_digest
    )


class RelevanceHostProjectionMaintenanceAuthorizer(Protocol):
    """Check the exact grant; canonical checks may return read-release evidence."""

    def __call__(
        self,
        authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
        *,
        storage: ProjectionStorageSession | None = None,
    ) -> MaintenanceAuthorizationRead | None: ...


class RelevanceHostProjectionProviderPlanCompleter(Protocol):
    """Host completion checks the supplied grant before reading source cardinality."""

    def __call__(
        self,
        *,
        source: ActivatedRelevanceSource,
        activated_records: tuple[ActivatedDomainRecordType, ...],
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        generation: int,
        embedding_preplan: RelevanceHostProjectionEmbeddingPreplan,
        require_maintenance_authorization: Callable[
            [ProjectionStorageSession | None], MaintenanceAuthorizationRead | None
        ],
    ) -> RelevanceHostProjectionProviderPlan: ...


@dataclass(frozen=True, slots=True)
class RelevanceHostProjectionPlanningObservation:
    """Host facts owned by one current read phase; never supplied to a provider."""

    storage: ProjectionStorageSession
    _configuration_reader: Callable = field(repr=False, compare=False)
    _settings_reader: Callable = field(repr=False, compare=False)

    @property
    def session(self):
        return self.storage.source.session

    def read_configuration(self, plugin_ids):
        return self._configuration_reader(plugin_ids)

    def read_settings(self, plugin_id):
        return self._settings_reader(plugin_id)


class RelevanceHostProjectionPlanRevalidator(Protocol):
    """Revalidate retained pure planning output through one host observation.

    None requests ordinary preparation outside that observation. A provider
    callback, compatibility proof or cold model lookup cannot run inside it.
    """

    def __call__(
        self,
        *,
        read_authorization: Callable[
            [RelevanceHostProjectionPlanningObservation],
            PreparedRelevanceHostProjectionAuthorization | None,
        ],
        require_maintenance_authorization: RelevanceHostProjectionMaintenanceAuthorizer,
        current_request=None,
        consume_retained: Callable | None = None,
        planning_request=None,
    ) -> (
        tuple[PreparedRelevanceHostProjectionAuthorization, RelevanceHostProjectionProviderPlan]
        | None
    ): ...


@dataclass(frozen=True, slots=True, repr=False)
class PreparedRelevanceHostProjectionAuthorization:
    """Content-free route and exact target/binding used by the grant ceremony."""

    source: ActivatedRelevanceSource
    activated_records: tuple[ActivatedDomainRecordType, ...]
    selected_authority: ResolvedDomainRecordAuthority
    sealed_route: SealedRelevanceRoute
    source_coordinate: RelevanceHostLocalSourceCoordinate
    generation: int
    maintenance_authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope = field(
        repr=False
    )
    embedding_preplan: RelevanceHostProjectionEmbeddingPreplan = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.generation) is not int
            or self.generation < 1
            or type(self.embedding_preplan) is not RelevanceHostProjectionEmbeddingPreplan
            or type(self.maintenance_authority_scope)
            is not RelevanceHostProjectionMaintenanceAuthorityScope
            or self.source_coordinate.maintenance_authority_scope_digest
            != self.maintenance_authority_scope.digest
        ):
            raise ValueError("prepared relevance authorization is inconsistent")

    @property
    def target_authority_id(self) -> str:
        return f"{self.source.source_plugin_id}/{self.selected_authority.mode.id}"


@dataclass(frozen=True, slots=True, repr=False)
class PreparedRelevanceHostProjection:
    source: ActivatedRelevanceSource
    activated_records: tuple[ActivatedDomainRecordType, ...]
    selected_authority: ResolvedDomainRecordAuthority
    sealed_route: SealedRelevanceRoute
    source_coordinate: RelevanceHostLocalSourceCoordinate
    maintenance_authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope = field(
        repr=False
    )
    embedding_preplan: RelevanceHostProjectionEmbeddingPreplan = field(repr=False)
    provider_plan: RelevanceHostProjectionProviderPlan = field(repr=False)
    worker: RelevanceProjectionWorkerRuntimeFacet = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.maintenance_authority_scope)
            is not RelevanceHostProjectionMaintenanceAuthorityScope
            or self.source_coordinate.maintenance_authority_scope_digest
            != self.maintenance_authority_scope.digest
        ):
            raise ValueError("prepared relevance maintenance authority is inconsistent")

    @property
    def target_authority_id(self) -> str:
        return f"{self.source.source_plugin_id}/{self.selected_authority.mode.id}"


@dataclass(frozen=True, slots=True, repr=False)
class PreparedRelevanceHostProjectionRecovery:
    """Content-free exact provider custody for receipt recovery only."""

    source: ActivatedRelevanceSource
    selected_authority: ResolvedDomainRecordAuthority
    sealed_route: SealedRelevanceRoute
    source_coordinate: RelevanceHostLocalSourceCoordinate
    activated_provider: ActivatedPluginManifest = field(repr=False)
    worker: RelevanceProjectionWorkerRuntimeFacet = field(repr=False)

    @property
    def target_authority_id(self) -> str:
        return f"{self.source.source_plugin_id}/{self.selected_authority.mode.id}"


PreparedRelevanceHostProjectionOperation = (
    PreparedRelevanceHostProjection | PreparedRelevanceHostProjectionRecovery
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionBatch:
    from_revision: int
    through_revision: int
    items: tuple[Mapping[str, Any], ...] = field(repr=False)
    tombstones: tuple[Mapping[str, Any], ...] = field(repr=False)
    batch_digest: str

    def __post_init__(self) -> None:
        if (
            type(self.from_revision) is not int
            or self.from_revision < 1
            or type(self.through_revision) is not int
            or self.through_revision < self.from_revision
            or type(self.items) is not tuple
            or len(self.items) > MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS
            or type(self.tombstones) is not tuple
            or len(self.tombstones) > MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES
            or not _is_digest(self.batch_digest)
        ):
            raise ValueError("relevance projection batch is invalid")


def _attempt(
    state: RelevanceHostProjectionMaintenanceState,
    reason_code: str,
    record: RelevanceHostProjectionCoordinationRecord | None = None,
    *,
    more_work: bool | None = None,
) -> RelevanceHostProjectionMaintenanceAttempt:
    return RelevanceHostProjectionMaintenanceAttempt(
        state=state,
        reason_code=reason_code,
        job_id=None if record is None else record.job_id,
        more_work=(state is not RelevanceHostProjectionMaintenanceState.IDLE)
        if more_work is None
        else more_work,
    )


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _is_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _freeze_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    return freeze_json_like(dict(payload))


def embedding_revalidation(require_current: Callable[[], None]) -> str | None:
    try:
        require_current()
    except RelevanceMaterialIneligible:
        from branespace.app.services.models.embedding.bound_types import _CLEAN_PARENT_REFUSAL

        return _CLEAN_PARENT_REFUSAL
    except Exception:
        return "relevance projection operation is no longer current"
    return None


__all__ = (
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS",
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES",
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES",
    "MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS",
    "RELEVANCE_HOST_PROJECTION_ACTOR_ID",
    "RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL",
    "RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID",
    "PreparedRelevanceHostProjectionAuthorization",
    "PreparedRelevanceHostProjection",
    "PreparedRelevanceHostProjectionOperation",
    "PreparedRelevanceHostProjectionRecovery",
    "RelevanceHostProjectionBatch",
    "RelevanceHostProjectionMaintenanceAttempt",
    "RelevanceHostProjectionMaintenanceAuthorizer",
    "RelevanceHostProjectionMaintenanceState",
    "RelevanceHostProjectionMaintenanceUnavailable",
    "RelevanceHostProjectionPermissionUnavailable",
    "RelevanceHostProjectionEmbeddingPreplan",
    "RelevanceHostProjectionEmbeddingPreplanResolver",
    "RelevanceHostProjectionProviderPlan",
    "RelevanceHostProjectionProviderPlanCompleter",
    "RelevanceHostProjectionReconciliation",
    "RelevanceHostProjectionRouteDrifted",
    "RelevanceHostProjectionSourceAdvanced",
)


def same_prepared_execution(
    left: PreparedRelevanceHostProjection,
    right: PreparedRelevanceHostProjection,
) -> bool:
    return (
        left.source == right.source
        and left.activated_records == right.activated_records
        and left.selected_authority == right.selected_authority
        and left.sealed_route == right.sealed_route
        and left.source_coordinate.stable_identity_digest
        == right.source_coordinate.stable_identity_digest
        and left.provider_plan == right.provider_plan
        and left.worker is right.worker
    )


def same_prepared_recovery_execution(
    left: PreparedRelevanceHostProjectionRecovery,
    right: PreparedRelevanceHostProjectionRecovery,
) -> bool:
    """Compare recovery custody while ignoring the mutable corpus watermark."""

    return (
        left.source == right.source
        and left.selected_authority == right.selected_authority
        and left.sealed_route == right.sealed_route
        and left.source_coordinate.stable_identity_digest
        == right.source_coordinate.stable_identity_digest
        and left.activated_provider == right.activated_provider
        and left.worker is right.worker
    )


def record_matches_prepared(
    record: RelevanceHostProjectionCoordinationRecord,
    prepared: PreparedRelevanceHostProjection,
) -> bool:
    authorization = record.authorization.payload
    coordinate = prepared.source_coordinate
    route = prepared.sealed_route
    plan = prepared.provider_plan
    return (
        record.operation_route_digest == route.operation_route_digest
        and record.maintenance_route_digest == coordinate.maintenance_route_digest(route)
        and authorization["source_authority_id"] == coordinate.source_authority_id
        and authorization["source_corpus_id"] == coordinate.source_corpus_id
        and authorization["privacy_scope_digest"] == coordinate.privacy_scope_digest
        and authorization["tenant_scope_digest"] == coordinate.tenant_scope_digest
        and authorization["maintenance_authority_scope_digest"]
        == coordinate.maintenance_authority_scope_digest
        and record.facet_set == coordinate.facet_set
        and authorization["source_plugin_id"] == prepared.source.source_plugin_id
        and authorization["provider_id"] == route.provider.provider_id
        and authorization["provider_plugin_id"] == route.provider.provider_plugin_id
        and authorization["provider_runtime_artifact_digest"]
        == route.provider.provider_runtime_artifact_digest
        and authorization["embedding_target_digest"] == plan.embedding_target_digest
        and authorization["embedding_binding_digest"] == plan.embedding_binding_digest
        and record.ranking_descriptor == plan.ranking_descriptor
        and record.authorization.target_generation.maintenance_route_digest
        == record.maintenance_route_digest
        and record.authorization.target_generation.projection_space_digest
        == plan.ranking_descriptor.projection_space_digest
        and record.authorization.target_generation.base_generation_digest
        == (None if record.base_generation is None else record.base_generation.digest)
    )


def record_matches_recovery(
    record: RelevanceHostProjectionCoordinationRecord,
    prepared: PreparedRelevanceHostProjectionRecovery,
    *,
    retirement: bool = False,
) -> bool:
    """Match only durable/content-free facts needed to recover one exact operation."""

    authorization = record.authorization.payload
    coordinate = prepared.source_coordinate
    route = prepared.sealed_route
    provider = prepared.activated_provider
    worker = prepared.worker
    return (
        (retirement or record.operation_route_digest == route.operation_route_digest)
        and (
            retirement
            or record.maintenance_route_digest == coordinate.maintenance_route_digest(route)
        )
        and authorization["source_authority_id"] == coordinate.source_authority_id
        and authorization["source_corpus_id"] == coordinate.source_corpus_id
        and authorization["privacy_scope_digest"] == coordinate.privacy_scope_digest
        and authorization["tenant_scope_digest"] == coordinate.tenant_scope_digest
        and record.facet_set == coordinate.facet_set
        and authorization["source_plugin_id"] == prepared.source.source_plugin_id
        and authorization["provider_id"] == route.provider.provider_id
        and authorization["provider_plugin_id"] == route.provider.provider_plugin_id
        and (
            retirement
            or authorization["provider_runtime_artifact_digest"]
            == route.provider.provider_runtime_artifact_digest
        )
        and provider.plugin_id == route.provider.provider_plugin_id
        and provider.version == route.provider.provider_plugin_version
        and provider.manifest_digest == route.provider.provider_manifest_digest
        and provider.runtime_artifact_revision == route.provider.provider_runtime_artifact_revision
        and worker.provider_id == route.provider.provider_id
        and worker.provider_plugin_id == route.provider.provider_plugin_id
        and worker.worker_facet_id == RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
        and record.authorization.target_generation.maintenance_route_digest
        == record.maintenance_route_digest
    )


def same_relevance_host_projection_ranking_recipe(
    left: RelevanceHostProjectionRankingDescriptor,
    right: RelevanceHostProjectionRankingDescriptor,
) -> bool:
    """Compare provider ranking semantics without the new generation number."""

    if (
        type(left) is not RelevanceHostProjectionRankingDescriptor
        or type(right) is not RelevanceHostProjectionRankingDescriptor
    ):
        return False
    left_payload = dict(left.payload)
    right_payload = dict(right.payload)
    left_payload.pop("index_generation")
    right_payload.pop("index_generation")
    return left_payload == right_payload


_CORE_EFFECT_UNRESOLVED_SCHEMA_ID = "relevance.projection.host_local.core_effect_unresolved.v1"
_CORE_EFFECT_UNRESOLVED_REASONS = frozenset(
    {"provider_recovery_authority_unavailable", "provider_recovery_proof_invalid"}
)


def core_effect_unresolved_digest(
    *,
    record: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    reason: str = "provider_recovery_authority_unavailable",
) -> str:
    """Seal Core evidence when the exact provider recovery route has drifted."""

    if record.inflight_operation != operation or reason not in _CORE_EFFECT_UNRESOLVED_REASONS:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "unresolved relevance projection operation is unavailable"
        )
    return _canonical_digest(
        {
            "schema_id": _CORE_EFFECT_UNRESOLVED_SCHEMA_ID,
            "schema_version": 1,
            "outcome": "outcome_unknown",
            "reason": reason,
            "authorization_digest": record.authorization_digest,
            "operation_digest": operation.digest,
            "operation_route_digest": record.operation_route_digest,
            "maintenance_route_digest": record.maintenance_route_digest,
            "target_generation_digest": record.target_generation_digest,
            "ranking_descriptor_digest": record.ranking_descriptor.digest,
        }
    )
