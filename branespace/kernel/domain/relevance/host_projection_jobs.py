from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.extensions.runtime import Job, JobState
from branespace.kernel.domain.relevance._host_projection_common import (
    MAX_RELEVANCE_HOST_PROJECTION_DIMENSIONS,
    MAX_RELEVANCE_HOST_PROJECTION_FACETS,
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RELEVANCE_HOST_PROJECTION_BASE_GENERATION_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_CHECKPOINT_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_GENERATION_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_JOB_AUTHORIZATION_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_JOB_METADATA_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_ROUTE_DIGEST_PROTOCOL,
    RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionSpaceKind,
    RelevanceHostProjectionValidationError,
    _authority,
    _canonical_digest,
    _digest,
    _exact_fields,
    _fixed,
    _identifier,
    _nonnegative_revision,
    _object,
    _positive_revision,
    _schema,
    _text,
    _uuid,
    validate_relevance_host_projection_coverage_state,
    validate_relevance_host_projection_lifecycle_state,
    validate_relevance_host_projection_operation_kind,
    validate_relevance_host_projection_readiness_state,
)
from branespace.kernel.domain.relevance._host_projection_coordination import (
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionPromotionMetadata,
)
from branespace.kernel.domain.relevance._host_projection_facets import (
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
)
from branespace.kernel.domain.relevance._host_projection_ranking import (
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_GENERATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "generation",
        "maintenance_route_digest",
        "projection_space_digest",
        "base_generation_digest",
    }
)
_BASE_GENERATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "job_id",
        "generation",
        "maintenance_route_digest",
        "projection_space_digest",
        "target_generation_digest",
        "ranking_descriptor_digest",
        "checkpoint_digest",
        "indexed_through_revision",
        "provider_receipt_digest",
    }
)
_JOB_METADATA_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "job_type",
        "operation_route_digest",
        "maintenance_route_digest",
        "source_authority_id",
        "source_corpus_id",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "source_plugin_id",
        "facet_set",
        "provider_id",
        "provider_plugin_id",
        "provider_runtime_artifact_digest",
        "embedding_target_digest",
        "embedding_binding_digest",
        "target_generation",
        "base_generation",
        "base_generation_digest",
        "ranking_descriptor",
        "maintenance_authority_scope_schema_id",
        "maintenance_authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
_JOB_AUTHORIZATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "job_id",
        "job_type",
        "job_metadata_digest",
        "operation_route_digest",
        "maintenance_route_digest",
        "source_authority_id",
        "source_corpus_id",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "source_plugin_id",
        "facet_set",
        "provider_id",
        "provider_plugin_id",
        "provider_runtime_artifact_digest",
        "embedding_target_digest",
        "embedding_binding_digest",
        "target_generation",
        "base_generation",
        "base_generation_digest",
        "ranking_descriptor",
        "maintenance_authority_scope_schema_id",
        "maintenance_authority_scope_digest",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionGeneration:
    generation: int
    maintenance_route_digest: str
    projection_space_digest: str
    base_generation_digest: str | None

    def __post_init__(self) -> None:
        _positive_revision("generation", self.generation)
        _digest("maintenance_route_digest", self.maintenance_route_digest)
        _digest("projection_space_digest", self.projection_space_digest)
        if self.base_generation_digest is not None:
            _digest("base_generation_digest", self.base_generation_digest)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_GENERATION_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "generation": self.generation,
                "maintenance_route_digest": self.maintenance_route_digest,
                "projection_space_digest": self.projection_space_digest,
                "base_generation_digest": self.base_generation_digest,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionGeneration:
        payload = _object(value, "target generation")
        _exact_fields(payload, _GENERATION_FIELDS, "target generation")
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_GENERATION_SCHEMA_ID,
            "target generation",
        )
        return cls(
            generation=payload["generation"],
            maintenance_route_digest=payload["maintenance_route_digest"],
            projection_space_digest=payload["projection_space_digest"],
            base_generation_digest=payload["base_generation_digest"],
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionBaseGeneration:
    job_id: str
    generation: int
    maintenance_route_digest: str
    projection_space_digest: str
    target_generation_digest: str
    ranking_descriptor_digest: str
    checkpoint_digest: str
    indexed_through_revision: int
    provider_receipt_digest: str

    def __post_init__(self) -> None:
        _uuid("job_id", self.job_id)
        _positive_revision("generation", self.generation)
        for field_name in (
            "maintenance_route_digest",
            "projection_space_digest",
            "target_generation_digest",
            "ranking_descriptor_digest",
            "checkpoint_digest",
            "provider_receipt_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        _nonnegative_revision("indexed_through_revision", self.indexed_through_revision)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_BASE_GENERATION_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "job_id": self.job_id,
                "generation": self.generation,
                "maintenance_route_digest": self.maintenance_route_digest,
                "projection_space_digest": self.projection_space_digest,
                "target_generation_digest": self.target_generation_digest,
                "ranking_descriptor_digest": self.ranking_descriptor_digest,
                "checkpoint_digest": self.checkpoint_digest,
                "indexed_through_revision": self.indexed_through_revision,
                "provider_receipt_digest": self.provider_receipt_digest,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionBaseGeneration:
        payload = _object(value, "base generation")
        _exact_fields(payload, _BASE_GENERATION_FIELDS, "base generation")
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_BASE_GENERATION_SCHEMA_ID,
            "base generation",
        )
        return cls(
            job_id=payload["job_id"],
            generation=payload["generation"],
            maintenance_route_digest=payload["maintenance_route_digest"],
            projection_space_digest=payload["projection_space_digest"],
            target_generation_digest=payload["target_generation_digest"],
            ranking_descriptor_digest=payload["ranking_descriptor_digest"],
            checkpoint_digest=payload["checkpoint_digest"],
            indexed_through_revision=payload["indexed_through_revision"],
            provider_receipt_digest=payload["provider_receipt_digest"],
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionJobMetadata:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_relevance_host_projection_job_metadata(self.payload),
        )

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionJobMetadata:
        return cls(value)

    @classmethod
    def from_parts(
        cls,
        *,
        operation_route_digest: str,
        source_authority_id: str,
        source_corpus_id: str,
        privacy_scope_digest: str,
        tenant_scope_digest: str,
        source_plugin_id: str,
        facet_set: RelevanceHostProjectionFacetSet,
        provider_id: str,
        provider_plugin_id: str,
        provider_runtime_artifact_digest: str,
        embedding_target_digest: str,
        embedding_binding_digest: str,
        target_generation: RelevanceHostProjectionGeneration,
        base_generation: RelevanceHostProjectionBaseGeneration | None,
        ranking_descriptor: RelevanceHostProjectionRankingDescriptor,
        maintenance_authority_scope_digest: str,
    ) -> RelevanceHostProjectionJobMetadata:
        if type(target_generation) is not RelevanceHostProjectionGeneration:
            raise RelevanceHostProjectionValidationError(
                "target_generation must be a RelevanceHostProjectionGeneration."
            )
        if type(ranking_descriptor) is not RelevanceHostProjectionRankingDescriptor:
            raise RelevanceHostProjectionValidationError(
                "ranking_descriptor must be a RelevanceHostProjectionRankingDescriptor."
            )
        if type(facet_set) is not RelevanceHostProjectionFacetSet:
            raise RelevanceHostProjectionValidationError(
                "facet_set must be a RelevanceHostProjectionFacetSet."
            )
        exact_base = _optional_base_generation(base_generation)
        _validate_generation_ranking(target_generation, ranking_descriptor, exact_base)
        maintenance_route_digest = derive_relevance_host_projection_maintenance_route_digest(
            operation_route_digest=operation_route_digest,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            privacy_scope_digest=privacy_scope_digest,
            tenant_scope_digest=tenant_scope_digest,
            source_plugin_id=source_plugin_id,
            facet_set=facet_set,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_runtime_artifact_digest=provider_runtime_artifact_digest,
            maintenance_authority_scope_digest=maintenance_authority_scope_digest,
        )
        if target_generation.maintenance_route_digest != maintenance_route_digest:
            raise RelevanceHostProjectionValidationError(
                "target generation does not match the maintenance route."
            )
        return cls(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_JOB_METADATA_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "job_type": RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                "operation_route_digest": operation_route_digest,
                "maintenance_route_digest": maintenance_route_digest,
                "source_authority_id": source_authority_id,
                "source_corpus_id": source_corpus_id,
                "privacy_scope_digest": privacy_scope_digest,
                "tenant_scope_digest": tenant_scope_digest,
                "source_plugin_id": source_plugin_id,
                "facet_set": dict(facet_set.payload),
                "provider_id": provider_id,
                "provider_plugin_id": provider_plugin_id,
                "provider_runtime_artifact_digest": provider_runtime_artifact_digest,
                "embedding_target_digest": embedding_target_digest,
                "embedding_binding_digest": embedding_binding_digest,
                "target_generation": dict(target_generation.payload),
                "base_generation": (None if exact_base is None else dict(exact_base.payload)),
                "base_generation_digest": (None if exact_base is None else exact_base.digest),
                "ranking_descriptor": dict(ranking_descriptor.payload),
                "maintenance_authority_scope_schema_id": (
                    RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID
                ),
                "maintenance_authority_scope_digest": (maintenance_authority_scope_digest),
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @property
    def target_generation(self) -> RelevanceHostProjectionGeneration:
        return RelevanceHostProjectionGeneration.from_payload(self.payload["target_generation"])

    @property
    def ranking_descriptor(self) -> RelevanceHostProjectionRankingDescriptor:
        return RelevanceHostProjectionRankingDescriptor.from_payload(
            self.payload["ranking_descriptor"]
        )

    @property
    def base_generation(self) -> RelevanceHostProjectionBaseGeneration | None:
        value = self.payload["base_generation"]
        return None if value is None else RelevanceHostProjectionBaseGeneration.from_payload(value)

    @property
    def facet_set(self) -> RelevanceHostProjectionFacetSet:
        return RelevanceHostProjectionFacetSet.from_payload(self.payload["facet_set"])


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionJobAuthorization:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_relevance_host_projection_job_authorization(self.payload),
        )

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionJobAuthorization:
        return cls(value)

    @classmethod
    def from_metadata(
        cls,
        *,
        job_id: str,
        metadata: RelevanceHostProjectionJobMetadata,
    ) -> RelevanceHostProjectionJobAuthorization:
        if type(metadata) is not RelevanceHostProjectionJobMetadata:
            raise RelevanceHostProjectionValidationError(
                "metadata must be a RelevanceHostProjectionJobMetadata."
            )
        payload = metadata.payload
        return cls(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_JOB_AUTHORIZATION_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "job_id": job_id,
                "job_type": RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                "job_metadata_digest": metadata.digest,
                "operation_route_digest": payload["operation_route_digest"],
                "maintenance_route_digest": payload["maintenance_route_digest"],
                "source_authority_id": payload["source_authority_id"],
                "source_corpus_id": payload["source_corpus_id"],
                "privacy_scope_digest": payload["privacy_scope_digest"],
                "tenant_scope_digest": payload["tenant_scope_digest"],
                "source_plugin_id": payload["source_plugin_id"],
                "facet_set": dict(payload["facet_set"]),
                "provider_id": payload["provider_id"],
                "provider_plugin_id": payload["provider_plugin_id"],
                "provider_runtime_artifact_digest": payload["provider_runtime_artifact_digest"],
                "embedding_target_digest": payload["embedding_target_digest"],
                "embedding_binding_digest": payload["embedding_binding_digest"],
                "target_generation": dict(payload["target_generation"]),
                "base_generation": (
                    None if payload["base_generation"] is None else dict(payload["base_generation"])
                ),
                "base_generation_digest": payload["base_generation_digest"],
                "ranking_descriptor": dict(payload["ranking_descriptor"]),
                "maintenance_authority_scope_schema_id": payload[
                    "maintenance_authority_scope_schema_id"
                ],
                "maintenance_authority_scope_digest": payload["maintenance_authority_scope_digest"],
            }
        )

    @property
    def job_id(self) -> str:
        return self.payload["job_id"]

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @property
    def target_generation(self) -> RelevanceHostProjectionGeneration:
        return RelevanceHostProjectionGeneration.from_payload(self.payload["target_generation"])

    @property
    def ranking_descriptor(self) -> RelevanceHostProjectionRankingDescriptor:
        return RelevanceHostProjectionRankingDescriptor.from_payload(
            self.payload["ranking_descriptor"]
        )

    @property
    def base_generation(self) -> RelevanceHostProjectionBaseGeneration | None:
        value = self.payload["base_generation"]
        return None if value is None else RelevanceHostProjectionBaseGeneration.from_payload(value)

    @property
    def facet_set(self) -> RelevanceHostProjectionFacetSet:
        return RelevanceHostProjectionFacetSet.from_payload(self.payload["facet_set"])


def validate_relevance_host_projection_job_metadata(value: Any) -> Mapping[str, Any]:
    payload = _object(value, "host projection Job metadata")
    _exact_fields(payload, _JOB_METADATA_FIELDS, "host projection Job metadata")
    _schema(
        payload,
        RELEVANCE_HOST_PROJECTION_JOB_METADATA_SCHEMA_ID,
        "host projection Job metadata",
    )
    _fixed("job_type", payload["job_type"], RELEVANCE_HOST_PROJECTION_JOB_TYPE)
    _validate_common_projection_identity(payload)
    if payload["payload_persisted"] is not False or payload["response_data_persisted"] is not False:
        raise RelevanceHostProjectionValidationError(
            "host projection Job metadata cannot persist payload or response data."
        )
    return freeze_json_like(payload)


def validate_relevance_host_projection_job_authorization(
    value: Any,
) -> Mapping[str, Any]:
    payload = _object(value, "host projection Job authorization")
    _exact_fields(
        payload,
        _JOB_AUTHORIZATION_FIELDS,
        "host projection Job authorization",
    )
    _schema(
        payload,
        RELEVANCE_HOST_PROJECTION_JOB_AUTHORIZATION_SCHEMA_ID,
        "host projection Job authorization",
    )
    _uuid("job_id", payload["job_id"])
    _fixed("job_type", payload["job_type"], RELEVANCE_HOST_PROJECTION_JOB_TYPE)
    _digest("job_metadata_digest", payload["job_metadata_digest"])
    _validate_common_projection_identity(payload)
    return freeze_json_like(payload)


def derive_relevance_host_projection_maintenance_route_digest(
    *,
    operation_route_digest: str,
    source_authority_id: str,
    source_corpus_id: str,
    privacy_scope_digest: str,
    tenant_scope_digest: str,
    source_plugin_id: str,
    facet_set: RelevanceHostProjectionFacetSet,
    provider_id: str,
    provider_plugin_id: str,
    provider_runtime_artifact_digest: str,
    maintenance_authority_scope_digest: str,
) -> str:
    """Bind a reusable route independently of its revocable authority grant.

    ``maintenance_authority_scope_digest`` remains a required, validated Job
    authorization fact. It is deliberately not hashed into the stable route:
    the exact embedding target and binding are selected by the pure provider
    planner before Core can derive that full scope, and authorization changes
    must not fork the underlying source/provider route identity.
    """

    _digest("operation_route_digest", operation_route_digest)
    _authority("source_authority_id", source_authority_id)
    _text("source_corpus_id", source_corpus_id, maximum=255)
    _digest("privacy_scope_digest", privacy_scope_digest)
    _digest("tenant_scope_digest", tenant_scope_digest)
    _identifier("source_plugin_id", source_plugin_id)
    if type(facet_set) is not RelevanceHostProjectionFacetSet:
        raise RelevanceHostProjectionValidationError(
            "facet_set must be a RelevanceHostProjectionFacetSet."
        )
    if facet_set.source_plugin_id != source_plugin_id:
        raise RelevanceHostProjectionValidationError("facet set contains a foreign source plugin.")
    _identifier("provider_id", provider_id)
    _identifier("provider_plugin_id", provider_plugin_id)
    _digest("provider_runtime_artifact_digest", provider_runtime_artifact_digest)
    _digest(
        "maintenance_authority_scope_digest",
        maintenance_authority_scope_digest,
    )
    return _canonical_digest(
        {
            "protocol": RELEVANCE_HOST_PROJECTION_MAINTENANCE_ROUTE_DIGEST_PROTOCOL,
            "operation_route_digest": operation_route_digest,
            "source_authority_id": source_authority_id,
            "source_corpus_id": source_corpus_id,
            "privacy_scope_digest": privacy_scope_digest,
            "tenant_scope_digest": tenant_scope_digest,
            "source_plugin_id": source_plugin_id,
            "facet_set_digest": facet_set.digest,
            "provider_id": provider_id,
            "provider_plugin_id": provider_plugin_id,
            "provider_runtime_artifact_digest": provider_runtime_artifact_digest,
        }
    )


def _validate_common_projection_identity(payload: Mapping[str, Any]) -> None:
    _digest("operation_route_digest", payload["operation_route_digest"])
    _digest("maintenance_route_digest", payload["maintenance_route_digest"])
    _authority("source_authority_id", payload["source_authority_id"])
    _text("source_corpus_id", payload["source_corpus_id"], maximum=255)
    _digest("privacy_scope_digest", payload["privacy_scope_digest"])
    _digest("tenant_scope_digest", payload["tenant_scope_digest"])
    source_plugin_id = _identifier("source_plugin_id", payload["source_plugin_id"])
    facet_set = RelevanceHostProjectionFacetSet.from_payload(payload["facet_set"])
    if facet_set.source_plugin_id != source_plugin_id:
        raise RelevanceHostProjectionValidationError("facet set contains a foreign source plugin.")
    _identifier("provider_id", payload["provider_id"])
    _identifier("provider_plugin_id", payload["provider_plugin_id"])
    _digest(
        "provider_runtime_artifact_digest",
        payload["provider_runtime_artifact_digest"],
    )
    _digest("embedding_target_digest", payload["embedding_target_digest"])
    _digest("embedding_binding_digest", payload["embedding_binding_digest"])
    expected_route = derive_relevance_host_projection_maintenance_route_digest(
        operation_route_digest=payload["operation_route_digest"],
        source_authority_id=payload["source_authority_id"],
        source_corpus_id=payload["source_corpus_id"],
        privacy_scope_digest=payload["privacy_scope_digest"],
        tenant_scope_digest=payload["tenant_scope_digest"],
        source_plugin_id=source_plugin_id,
        facet_set=facet_set,
        provider_id=payload["provider_id"],
        provider_plugin_id=payload["provider_plugin_id"],
        provider_runtime_artifact_digest=payload["provider_runtime_artifact_digest"],
        maintenance_authority_scope_digest=payload["maintenance_authority_scope_digest"],
    )
    if payload["maintenance_route_digest"] != expected_route:
        raise RelevanceHostProjectionValidationError(
            "maintenance route digest does not match the concrete projection scope."
        )
    generation = RelevanceHostProjectionGeneration.from_payload(payload["target_generation"])
    if generation.maintenance_route_digest != payload["maintenance_route_digest"]:
        raise RelevanceHostProjectionValidationError(
            "target generation does not match the sealed route."
        )
    descriptor = RelevanceHostProjectionRankingDescriptor.from_payload(
        payload["ranking_descriptor"]
    )
    raw_base = payload["base_generation"]
    base = (
        None if raw_base is None else RelevanceHostProjectionBaseGeneration.from_payload(raw_base)
    )
    raw_base_digest = payload["base_generation_digest"]
    if base is None:
        if raw_base_digest is not None:
            raise RelevanceHostProjectionValidationError(
                "base generation and digest must both be absent."
            )
    elif raw_base_digest != base.digest:
        raise RelevanceHostProjectionValidationError(
            "base generation digest does not match its coordinate."
        )
    _validate_generation_ranking(generation, descriptor, base)
    _fixed(
        "maintenance_authority_scope_schema_id",
        payload["maintenance_authority_scope_schema_id"],
        RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _digest(
        "maintenance_authority_scope_digest",
        payload["maintenance_authority_scope_digest"],
    )


def _validate_generation_ranking(
    generation: RelevanceHostProjectionGeneration,
    descriptor: RelevanceHostProjectionRankingDescriptor,
    base_generation: RelevanceHostProjectionBaseGeneration | None,
) -> None:
    if (
        generation.generation != descriptor.index_generation
        or generation.projection_space_digest != descriptor.projection_space_digest
        or generation.base_generation_digest
        != (None if base_generation is None else base_generation.digest)
    ):
        raise RelevanceHostProjectionValidationError(
            "target generation does not match the sealed ranking descriptor."
        )
    if base_generation is not None and (
        base_generation.projection_space_digest != generation.projection_space_digest
        or base_generation.generation >= generation.generation
    ):
        raise RelevanceHostProjectionValidationError(
            "base generation is not a compatible earlier promoted generation."
        )


def _optional_base_generation(
    value: object,
) -> RelevanceHostProjectionBaseGeneration | None:
    if value is None:
        return None
    if type(value) is not RelevanceHostProjectionBaseGeneration:
        raise RelevanceHostProjectionValidationError(
            "base_generation must be a RelevanceHostProjectionBaseGeneration or None."
        )
    return value


def require_projection_job_authorization(authorization, job):
    """Validate the exact ordinary Job underlying projection coordination."""
    if (
        type(authorization) is not RelevanceHostProjectionJobAuthorization
        or type(job) is not Job
        or job.id != authorization.job_id
        or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
        or job.state not in (JobState.QUEUED, JobState.RUNNING)
    ):
        raise RelevanceHostProjectionValidationError("Projection Job is no longer live.")
    metadata = RelevanceHostProjectionJobMetadata.from_payload(job.payload)
    actual = RelevanceHostProjectionJobAuthorization.from_metadata(job_id=job.id, metadata=metadata)
    if actual.payload != authorization.payload:
        raise RelevanceHostProjectionValidationError("Projection Job changed its authorization.")


__all__ = (
    "MAX_RELEVANCE_HOST_PROJECTION_DIMENSIONS",
    "MAX_RELEVANCE_HOST_PROJECTION_FACETS",
    "MAX_RELEVANCE_HOST_PROJECTION_REVISION",
    "RELEVANCE_HOST_PROJECTION_BASE_GENERATION_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_CHECKPOINT_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_GENERATION_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_JOB_AUTHORIZATION_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_JOB_METADATA_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_JOB_TYPE",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_MAINTENANCE_ROUTE_DIGEST_PROTOCOL",
    "RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION",
    "RelevanceHostProjectionBaseGeneration",
    "RelevanceHostProjectionCheckpoint",
    "RelevanceHostProjectionCoverageState",
    "RelevanceHostProjectionFacetDeclaration",
    "RelevanceHostProjectionFacetSet",
    "RelevanceHostProjectionGeneration",
    "RelevanceHostProjectionJobAuthorization",
    "RelevanceHostProjectionJobMetadata",
    "RelevanceHostProjectionLifecycleState",
    "RelevanceHostProjectionOperation",
    "RelevanceHostProjectionOperationKind",
    "RelevanceHostProjectionPromotionMetadata",
    "RelevanceHostProjectionRankingDescriptor",
    "RelevanceHostProjectionReadinessState",
    "RelevanceHostProjectionSpaceKind",
    "RelevanceHostProjectionValidationError",
    "derive_relevance_host_projection_maintenance_route_digest",
    "require_projection_job_authorization",
    "validate_relevance_host_projection_coverage_state",
    "validate_relevance_host_projection_job_authorization",
    "validate_relevance_host_projection_job_metadata",
    "validate_relevance_host_projection_lifecycle_state",
    "validate_relevance_host_projection_operation_kind",
    "validate_relevance_host_projection_readiness_state",
)
