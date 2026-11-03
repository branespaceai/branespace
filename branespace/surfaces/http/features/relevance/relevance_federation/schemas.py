from __future__ import annotations

import uuid
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER,
    MAX_RELEVANCE_QUERY_LINEAGE_ITEMS,
    MAX_RELEVANCE_QUERY_RESULTS,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.relevance.scoring.schemas import (
    RelevanceScoreDetailsResponse,
)

from .contracts import (
    RelevanceAuthorizationListProjection,
    RelevanceFederationEndpointProjection,
    RelevanceMaintenanceAuthorizationListProjection,
)

MAX_RELEVANCE_FEDERATION_HTTP_ROUTES = 64
MAX_RELEVANCE_FEDERATION_HTTP_CONTRIBUTIONS = MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES = 4_194_304

CanonicalIdentifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=255,
        pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$",
    ),
]
Sha256Digest = Annotated[
    str,
    StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$"),
]
AuthorityIdentifier = Annotated[
    str,
    StringConstraints(
        min_length=3,
        max_length=511,
        pattern=(
            r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
        ),
    ),
]
BraneIdentifier = Annotated[str, StringConstraints(min_length=1, max_length=255)]
RouteKind = Literal[
    "not_participating",
    "host_local_projection",
    "authority_local_provider",
]
ParticipatingRouteKind = Literal["host_local_projection", "authority_local_provider"]
DataEgressClass = Literal[
    "local_process",
    "local_network",
    "user_owned_remote",
    "external_provider",
]
ModelDataEgressClass = Literal[
    "none",
    "local_process",
    "local_network",
    "user_owned_remote",
    "external_provider",
    "delegated",
]
ProviderState = Literal["indexing", "ready", "degraded", "unavailable"]
CoverageState = Literal["complete", "partial", "lagging"]
FreshnessState = Literal["current", "stale", "indeterminate"]


class _ClosedHttpModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _require_canonical_focus_uuid(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("focus identifiers must be canonical RFC 4122 UUIDs.") from exc
    if parsed.version != 4 or parsed.variant != uuid.RFC_4122 or str(parsed) != value:
        raise ValueError("focus identifiers must be canonical RFC 4122 version-4 UUIDs.")
    return value


def _require_exact_boolean_true(value: object, *, field_name: str) -> object:
    if type(value) is not bool or value is not True:
        raise ValueError(f"{field_name} must be the boolean true.")
    return value


class RelevanceFederationQueryRequest(_ClosedHttpModel):
    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    max_results: int = Field(default=24, ge=1, le=MAX_RELEVANCE_QUERY_RESULTS)
    source_plugin_ids: list[CanonicalIdentifier] | None = Field(
        default=None, min_length=1, max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )

    @model_validator(mode="before")
    @classmethod
    def require_omitted_optional_focus(cls, value: object) -> object:
        if isinstance(value, dict):
            for name in ("focus_turn_id", "source_plugin_ids"):
                if name in value and value[name] is None:
                    raise ValueError(f"{name} must be omitted instead of null.")
        return value

    @field_validator("source_plugin_ids")
    @classmethod
    def require_unique_sources(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("source_plugin_ids must be unique.")
        return value

    @field_validator("focus_session_id", "focus_turn_id")
    @classmethod
    def require_canonical_rfc4122_uuid(cls, value: str | None) -> str | None:
        return _require_canonical_focus_uuid(value)


class RelevanceAuthorizationInspectRequest(_ClosedHttpModel):
    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)

    @model_validator(mode="before")
    @classmethod
    def require_omitted_optional_focus(cls, value: object) -> object:
        if isinstance(value, dict) and "focus_turn_id" in value and value["focus_turn_id"] is None:
            raise ValueError("focus_turn_id must be omitted instead of null.")
        return value

    @field_validator("focus_session_id", "focus_turn_id")
    @classmethod
    def require_canonical_rfc4122_uuid(cls, value: str | None) -> str | None:
        return _require_canonical_focus_uuid(value)


class _RelevanceAuthorizationMutationRequest(RelevanceAuthorizationInspectRequest):
    source_plugin_id: CanonicalIdentifier
    authority_scope_digest: Sha256Digest


class RelevanceAuthorizationGrantRequest(_RelevanceAuthorizationMutationRequest):
    authorize_exact_scope: Literal[True]

    @field_validator("authorize_exact_scope", mode="before")
    @classmethod
    def require_exact_boolean_true(cls, value: object) -> object:
        return _require_exact_boolean_true(value, field_name="authorize_exact_scope")


class RelevanceAuthorizationRevokeRequest(_RelevanceAuthorizationMutationRequest):
    revoke_exact_scope: Literal[True]

    @field_validator("revoke_exact_scope", mode="before")
    @classmethod
    def require_exact_boolean_true(cls, value: object) -> object:
        return _require_exact_boolean_true(value, field_name="revoke_exact_scope")


class RelevanceAuthorizationRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_id: AuthorityIdentifier | None
    authority_mode_id: CanonicalIdentifier | None
    route_kind: RouteKind | None
    state: Literal[
        "not_declared",
        "not_participating",
        "unavailable",
        "permission_needed",
        "authorized",
    ]
    reason_code: CanonicalIdentifier | None
    authority_scope_digest: Sha256Digest | None
    disclosure_class: Literal["query_vector", "query_content"] | None
    destination_id: CanonicalIdentifier | None
    data_egress_class: DataEgressClass | None

    @model_validator(mode="after")
    def require_closed_route_state(self) -> Self:
        authority_values = (self.authority_id, self.authority_mode_id, self.route_kind)
        scope_values = (
            self.authority_scope_digest,
            self.disclosure_class,
            self.destination_id,
            self.data_egress_class,
        )
        authority_present = all(value is not None for value in authority_values)
        scope_present = all(value is not None for value in scope_values)
        if any(value is not None for value in authority_values) and not authority_present:
            raise ValueError("relevance authorization route authority is incomplete.")
        if authority_present and self.authority_id != (
            f"{self.source_plugin_id}/{self.authority_mode_id}"
        ):
            raise ValueError("relevance authorization route authority is inconsistent.")
        if any(value is not None for value in scope_values) and not scope_present:
            raise ValueError("relevance authorization route scope is incomplete.")
        if scope_present and not authority_present:
            raise ValueError("relevance authorization scope requires its exact route.")

        if self.state == "not_declared":
            if authority_present or scope_present or self.reason_code is not None:
                raise ValueError("undeclared relevance routes cannot expose route facts.")
            return self
        if self.state == "not_participating":
            if (
                not authority_present
                or self.route_kind != "not_participating"
                or scope_present
                or self.reason_code is not None
            ):
                raise ValueError("nonparticipating relevance route facts are inconsistent.")
            return self
        if self.state == "unavailable":
            if self.reason_code is None:
                raise ValueError("unavailable relevance routes require a reason code.")
            if authority_present and self.route_kind == "not_participating":
                raise ValueError("unavailable relevance route kind is inconsistent.")
            return self
        if (
            not authority_present
            or self.route_kind == "not_participating"
            or not scope_present
            or self.reason_code is not None
        ):
            raise ValueError("active relevance authorization route facts are inconsistent.")
        return self


class RelevanceAuthorizationListResponse(_ClosedHttpModel):
    routes: list[RelevanceAuthorizationRouteResponse] = Field(
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )

    @model_validator(mode="after")
    def require_unique_sorted_sources(self) -> Self:
        sources = tuple(route.source_plugin_id for route in self.routes)
        if sources != tuple(sorted(sources)) or len(sources) != len(set(sources)):
            raise ValueError("relevance authorization routes must be uniquely sorted.")
        return self

    @classmethod
    def from_projection(
        cls,
        projection: RelevanceAuthorizationListProjection,
    ) -> RelevanceAuthorizationListResponse:
        if type(projection) is not RelevanceAuthorizationListProjection:
            raise TypeError("projection must be an exact relevance authorization projection.")
        return cls.model_validate(
            {
                "routes": [
                    {
                        "source_plugin_id": route.source_plugin_id,
                        "authority_id": route.authority_id,
                        "authority_mode_id": route.authority_mode_id,
                        "route_kind": route.route_kind,
                        "state": route.state,
                        "reason_code": route.reason_code,
                        "authority_scope_digest": route.authority_scope_digest,
                        "disclosure_class": route.disclosure_class,
                        "destination_id": route.destination_id,
                        "data_egress_class": route.data_egress_class,
                    }
                    for route in projection.routes
                ]
            }
        )


class RelevanceMaintenanceAuthorizationInspectRequest(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier | None = None


class _RelevanceMaintenanceAuthorizationMutationRequest(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_scope_digest: Sha256Digest


class RelevanceMaintenanceAuthorizationGrantRequest(
    _RelevanceMaintenanceAuthorizationMutationRequest
):
    authorize_exact_scope: Literal[True]

    @field_validator("authorize_exact_scope", mode="before")
    @classmethod
    def require_exact_boolean_true(cls, value: object) -> object:
        return _require_exact_boolean_true(value, field_name="authorize_exact_scope")


class RelevanceEmbeddingAuthorizationGrantRequest(RelevanceMaintenanceAuthorizationGrantRequest):
    embedding_binding_digest: Sha256Digest


class RelevanceMaintenanceAuthorizationRevokeRequest(
    _RelevanceMaintenanceAuthorizationMutationRequest
):
    revoke_exact_scope: Literal[True]

    @field_validator("revoke_exact_scope", mode="before")
    @classmethod
    def require_exact_boolean_true(cls, value: object) -> object:
        return _require_exact_boolean_true(value, field_name="revoke_exact_scope")


class RelevanceEmbeddingPermissionResponse(_ClosedHttpModel):
    includes_images: StrictBool = False
    caller_plugin_id: CanonicalIdentifier
    provider_id: CanonicalIdentifier
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    data_egress_class: ModelDataEgressClass
    authority_scope_digest: Sha256Digest
    binding_digest: Sha256Digest


class RelevanceSettingsReviewResponse(_ClosedHttpModel):
    plugin_id: CanonicalIdentifier
    saved_version: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    current_version: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class RelevanceMaintenanceAuthorizationRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    state: Literal["unavailable", "permission_needed", "authorized"]
    reason_code: CanonicalIdentifier | None
    authority_id: AuthorityIdentifier | None
    authority_mode_id: CanonicalIdentifier | None
    authority_scope_digest: Sha256Digest | None
    destination_id: CanonicalIdentifier | None
    data_egress_class: DataEgressClass | None
    embedding_recipient_id: CanonicalIdentifier | None
    embedding_data_egress_class: ModelDataEgressClass | None
    embedding_target_digest: Sha256Digest | None
    embedding_binding_digest: Sha256Digest | None
    embedding_permission: RelevanceEmbeddingPermissionResponse | None = None
    settings_review: RelevanceSettingsReviewResponse | None = None

    @model_validator(mode="after")
    def require_closed_maintenance_state(self) -> Self:
        if (self.settings_review is not None) != (
            self.state == "unavailable"
            and self.reason_code == "relevance.maintenance.settings_release_stale"
        ):
            raise ValueError("settings review prerequisite is inconsistent.")
        if (self.embedding_permission is not None) != (
            self.state == "unavailable"
            and self.reason_code == "relevance.maintenance.embedding_permission_needed"
        ):
            raise ValueError("embedding permission prerequisite is inconsistent.")
        facts = (
            self.authority_id,
            self.authority_mode_id,
            self.authority_scope_digest,
            self.destination_id,
            self.data_egress_class,
            self.embedding_recipient_id,
            self.embedding_data_egress_class,
            self.embedding_target_digest,
            self.embedding_binding_digest,
        )
        facts_present = all(value is not None for value in facts)
        if self.state == "unavailable":
            if self.reason_code is None or any(value is not None for value in facts):
                raise ValueError("unavailable maintenance route facts are inconsistent.")
            return self
        if (
            self.reason_code is not None
            or not facts_present
            or self.authority_id != f"{self.source_plugin_id}/{self.authority_mode_id}"
        ):
            raise ValueError("active maintenance route facts are inconsistent.")
        return self


class RelevanceMaintenanceAuthorizationListResponse(_ClosedHttpModel):
    routes: list[RelevanceMaintenanceAuthorizationRouteResponse] = Field(
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )

    @model_validator(mode="after")
    def require_unique_sorted_sources(self) -> Self:
        sources = tuple(route.source_plugin_id for route in self.routes)
        if sources != tuple(sorted(sources)) or len(sources) != len(set(sources)):
            raise ValueError("relevance maintenance authorization routes must be uniquely sorted.")
        return self

    @classmethod
    def from_projection(
        cls,
        projection: RelevanceMaintenanceAuthorizationListProjection,
    ) -> RelevanceMaintenanceAuthorizationListResponse:
        if type(projection) is not RelevanceMaintenanceAuthorizationListProjection:
            raise TypeError("projection must be an exact maintenance authorization projection.")
        return cls.model_validate(
            {
                "routes": [
                    {
                        "source_plugin_id": route.source_plugin_id,
                        "state": route.state,
                        "reason_code": route.reason_code,
                        "authority_id": route.authority_id,
                        "authority_mode_id": route.authority_mode_id,
                        "authority_scope_digest": route.authority_scope_digest,
                        "destination_id": route.destination_id,
                        "data_egress_class": route.data_egress_class,
                        "embedding_recipient_id": route.embedding_recipient_id,
                        "embedding_data_egress_class": (route.embedding_data_egress_class),
                        "embedding_target_digest": route.embedding_target_digest,
                        "embedding_binding_digest": route.embedding_binding_digest,
                        "embedding_permission": route.embedding_permission,
                        "settings_review": route.settings_review,
                    }
                    for route in projection.routes
                ]
            }
        )


class RelevanceFederationAlgorithmResponse(_ClosedHttpModel):
    algorithm_id: Literal["relevance.federation.ordinal_rrf_k60.v1"]
    algorithm_digest: Sha256Digest
    rank_constant: Literal[60]
    score_policy: Literal["provider_scores_not_compared"]


class RelevanceFederationNonparticipatingRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_id: AuthorityIdentifier
    authority_mode_id: CanonicalIdentifier
    route_kind: Literal["not_participating"]
    route_coordinate_digest: Sha256Digest


class RelevanceFederationFailedRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_id: AuthorityIdentifier
    authority_mode_id: CanonicalIdentifier
    route_kind: ParticipatingRouteKind
    route_coordinate_digest: Sha256Digest
    request_route_digest: Sha256Digest | None = None
    failure_code: CanonicalIdentifier


class RelevanceFederationDiscoveryFailedRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    failure_code: CanonicalIdentifier


class RelevanceFederationParticipatingRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_id: AuthorityIdentifier
    authority_mode_id: CanonicalIdentifier
    route_kind: ParticipatingRouteKind
    route_coordinate_digest: Sha256Digest
    request_route_digest: Sha256Digest
    operation_id: str = Field(min_length=36, max_length=36)
    provider_id: CanonicalIdentifier
    state: ProviderState
    coverage: CoverageState
    freshness: FreshnessState
    corpus_revision: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    indexed_through_revision: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    claim_count: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_RESULTS)

    @model_validator(mode="after")
    def require_canonical_provider_state(self) -> Self:
        if self.indexed_through_revision > self.corpus_revision:
            raise ValueError("indexed-through revision exceeds corpus revision")
        if self.coverage == "complete" and (
            self.indexed_through_revision != self.corpus_revision or self.freshness != "current"
        ):
            raise ValueError("complete relevance coverage is inconsistent")
        if self.coverage == "lagging" and (
            self.indexed_through_revision >= self.corpus_revision or self.freshness != "stale"
        ):
            raise ValueError("lagging relevance coverage is inconsistent")
        if self.coverage == "partial" and self.freshness != "indeterminate":
            raise ValueError("partial relevance coverage is inconsistent")
        if self.state in {"indexing", "unavailable"} and (
            self.coverage == "complete" or self.claim_count != 0
        ):
            raise ValueError("non-queryable relevance provider state is inconsistent")
        return self


class RelevanceFederationRoutesResponse(_ClosedHttpModel):
    participating: list[RelevanceFederationParticipatingRouteResponse] = Field(
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )
    nonparticipating: list[RelevanceFederationNonparticipatingRouteResponse] = Field(
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )
    failed: list[
        RelevanceFederationFailedRouteResponse | RelevanceFederationDiscoveryFailedRouteResponse
    ] = Field(max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES)
    incomplete: list[RelevanceFederationParticipatingRouteResponse] = Field(
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_ROUTES
    )

    @model_validator(mode="after")
    def require_bounded_unique_source_routes(self) -> Self:
        routes = (*self.participating, *self.nonparticipating, *self.failed)
        if len(routes) > MAX_RELEVANCE_FEDERATION_HTTP_ROUTES:
            raise ValueError("relevance federation exceeds its route bound")
        source_plugin_ids = tuple(route.source_plugin_id for route in routes)
        if len(set(source_plugin_ids)) != len(source_plugin_ids):
            raise ValueError("relevance federation contains duplicate source routes")
        for route in routes:
            if isinstance(route, RelevanceFederationDiscoveryFailedRouteResponse):
                continue
            authority_plugin_id, authority_mode_id = route.authority_id.split("/", maxsplit=1)
            if (
                authority_plugin_id != route.source_plugin_id
                or authority_mode_id != route.authority_mode_id
            ):
                raise ValueError("relevance federation route authority is inconsistent")
        incomplete_sources = tuple(route.source_plugin_id for route in self.incomplete)
        if len(set(incomplete_sources)) != len(incomplete_sources):
            raise ValueError("incomplete relevance routes are duplicated")
        participating_by_source = {route.source_plugin_id: route for route in self.participating}
        if any(
            participating_by_source.get(route.source_plugin_id) != route
            for route in self.incomplete
        ):
            raise ValueError("incomplete relevance routes are inconsistent")
        expected_incomplete_sources = {
            route.source_plugin_id
            for route in self.participating
            if not (
                route.state == "ready"
                and route.coverage == "complete"
                and route.freshness == "current"
            )
        }
        if set(incomplete_sources) != expected_incomplete_sources:
            raise ValueError("incomplete relevance routes do not match provider state")
        return self


class RelevanceBraneReferenceResponse(_ClosedHttpModel):
    authority_id: AuthorityIdentifier
    brane_type_id: CanonicalIdentifier
    brane_id: BraneIdentifier
    version_brane_type_id: CanonicalIdentifier
    version_brane_id: BraneIdentifier

    @field_validator("brane_id", "version_brane_id")
    @classmethod
    def require_unpadded_brane_id(cls, value: str) -> str:
        if value != value.strip() or "\x00" in value:
            raise ValueError("brane identifiers must be unpadded and contain no NUL.")
        return value


class RelevanceFacetResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    facet_id: CanonicalIdentifier
    facet_declaration_digest: Sha256Digest


class RelevanceSourceLineageResponse(_ClosedHttpModel):
    relation_type_id: CanonicalIdentifier
    source: RelevanceBraneReferenceResponse


class RelevanceEvidenceResponse(_ClosedHttpModel):
    evidence_type_id: CanonicalIdentifier
    evidence_digest: Sha256Digest


class RelevanceBasisResponse(_ClosedHttpModel):
    provider_id: CanonicalIdentifier
    algorithm_digest: Sha256Digest
    corpus_id: CanonicalIdentifier
    index_generation: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    ranking_space_digest: Sha256Digest
    corpus_revision: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    indexed_through_revision: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    coverage: CoverageState
    freshness: FreshnessState


class RelevanceContributionProviderResponse(_ClosedHttpModel):
    provider_id: CanonicalIdentifier
    provider_plugin_id: CanonicalIdentifier
    provider_class: CanonicalIdentifier
    provider_runtime_artifact_digest: Sha256Digest
    algorithm_id: CanonicalIdentifier
    algorithm_digest: Sha256Digest
    corpus_id: CanonicalIdentifier
    index_generation: int = Field(ge=0, le=MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER)
    ranking_space_id: CanonicalIdentifier
    ranking_space_digest: Sha256Digest
    rerank_rule_digest: Sha256Digest


class RelevanceContributionRouteResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    authority_id: AuthorityIdentifier
    authority_mode_id: CanonicalIdentifier
    route_kind: ParticipatingRouteKind
    route_coordinate_digest: Sha256Digest
    request_route_digest: Sha256Digest


def _require_source_lineage(
    target: RelevanceBraneReferenceResponse,
    parent: RelevanceBraneReferenceResponse,
    lineage: list[RelevanceSourceLineageResponse],
) -> None:
    # Immutable branes represent their own version and presentable source.
    if not lineage and not (
        target == parent
        and target.brane_id == target.version_brane_id
        and target.brane_type_id == target.version_brane_type_id
    ):
        raise ValueError("versioned or derived relevance targets require source lineage.")


class RelevanceFederationContributionResponse(_ClosedHttpModel):
    route: RelevanceContributionRouteResponse
    provider: RelevanceContributionProviderResponse
    provider_rank: int = Field(ge=1, le=MAX_RELEVANCE_QUERY_RESULTS)
    score_details: RelevanceScoreDetailsResponse | None = None
    target: RelevanceBraneReferenceResponse
    facet: RelevanceFacetResponse
    presentable_parent: RelevanceBraneReferenceResponse
    source_lineage: list[RelevanceSourceLineageResponse] = Field(
        max_length=MAX_RELEVANCE_QUERY_LINEAGE_ITEMS,
    )
    evidence: RelevanceEvidenceResponse
    basis: RelevanceBasisResponse

    @model_validator(mode="after")
    def require_source_lineage(self) -> Self:
        _require_source_lineage(self.target, self.presentable_parent, self.source_lineage)
        if self.score_details is not None and (
            self.score_details.ranking_space_id != self.provider.ranking_space_id
            or self.score_details.ranking_space_digest != self.provider.ranking_space_digest
        ):
            raise ValueError("relevance contribution score ranking space is inconsistent")
        return self


class RelevanceFederationResultResponse(_ClosedHttpModel):
    rank: int = Field(ge=1, le=MAX_RELEVANCE_QUERY_RESULTS)
    target: RelevanceBraneReferenceResponse
    facet: RelevanceFacetResponse
    presentable_parent: RelevanceBraneReferenceResponse
    source_lineage: list[RelevanceSourceLineageResponse] = Field(
        max_length=MAX_RELEVANCE_QUERY_LINEAGE_ITEMS,
    )
    contributions: list[RelevanceFederationContributionResponse] = Field(
        min_length=1,
        max_length=MAX_RELEVANCE_FEDERATION_HTTP_CONTRIBUTIONS,
    )

    @model_validator(mode="after")
    def require_source_lineage(self) -> Self:
        _require_source_lineage(self.target, self.presentable_parent, self.source_lineage)
        return self


class RelevanceFederationResponse(_ClosedHttpModel):
    focus_version_id: str | None = Field(default=None, max_length=512)
    schema_id: Literal["relevance.federation.v1"]
    schema_version: Literal[1]
    algorithm: RelevanceFederationAlgorithmResponse
    state: Literal["complete", "partial", "unavailable"]
    result_limit: int = Field(ge=1, le=MAX_RELEVANCE_QUERY_RESULTS)
    routes: RelevanceFederationRoutesResponse
    results: list[RelevanceFederationResultResponse] = Field(max_length=MAX_RELEVANCE_QUERY_RESULTS)

    @model_validator(mode="after")
    def require_contiguous_federated_ranks(self) -> Self:
        if tuple(item.rank for item in self.results) != tuple(range(1, len(self.results) + 1)):
            raise ValueError("federated result ranks must be contiguous.")
        if len(self.results) > self.result_limit:
            raise ValueError("federated results exceed result_limit.")
        participating_count = len(self.routes.participating)
        blocker_count = (
            len(self.routes.nonparticipating)
            + len(self.routes.failed)
            + len(self.routes.incomplete)
        )
        if blocker_count == 0:
            expected_state = "complete"
        elif participating_count > 0:
            expected_state = "partial"
        else:
            expected_state = "unavailable"
        if self.state != expected_state:
            raise ValueError("relevance federation state is inconsistent")
        if self.state == "unavailable" and self.results:
            raise ValueError("an unavailable relevance federation cannot contain results")
        participating_by_source = {
            route.source_plugin_id: route for route in self.routes.participating
        }
        retained_contributions: dict[str, int] = {}
        retained_provider_ranks: dict[str, set[int]] = {}
        for result in self.results:
            result_sources: set[str] = set()
            for contribution in result.contributions:
                route = contribution.route
                source_plugin_id = route.source_plugin_id
                participating = participating_by_source.get(source_plugin_id)
                basis = contribution.basis
                provider = contribution.provider
                if participating is None or (
                    route.authority_id != participating.authority_id
                    or route.authority_mode_id != participating.authority_mode_id
                    or route.route_kind != participating.route_kind
                    or route.route_coordinate_digest != participating.route_coordinate_digest
                    or route.request_route_digest != participating.request_route_digest
                    or provider.provider_id != participating.provider_id
                ):
                    raise ValueError("relevance contribution route is inconsistent")
                if (
                    basis.provider_id != provider.provider_id
                    or basis.algorithm_digest != provider.algorithm_digest
                    or basis.corpus_id != provider.corpus_id
                    or basis.index_generation != provider.index_generation
                    or basis.ranking_space_digest != provider.ranking_space_digest
                    or basis.corpus_revision != participating.corpus_revision
                    or basis.indexed_through_revision != participating.indexed_through_revision
                    or basis.coverage != participating.coverage
                    or basis.freshness != participating.freshness
                ):
                    raise ValueError("relevance contribution basis is inconsistent")
                if source_plugin_id in result_sources:
                    raise ValueError("relevance result contains duplicate route contributions")
                if contribution.provider_rank > participating.claim_count:
                    raise ValueError("relevance provider rank exceeds route claim count")
                route_ranks = retained_provider_ranks.setdefault(source_plugin_id, set())
                if contribution.provider_rank in route_ranks:
                    raise ValueError("relevance route contains duplicate provider ranks")
                route_ranks.add(contribution.provider_rank)
                result_sources.add(source_plugin_id)
                retained_contributions[source_plugin_id] = (
                    retained_contributions.get(source_plugin_id, 0) + 1
                )
        if any(
            retained_count > participating_by_source[source_plugin_id].claim_count
            for source_plugin_id, retained_count in retained_contributions.items()
        ):
            raise ValueError("relevance route contribution count is inconsistent")
        return self

    @classmethod
    def from_projection(
        cls,
        projection: RelevanceFederationEndpointProjection,
    ) -> RelevanceFederationResponse:
        if type(projection) is not RelevanceFederationEndpointProjection:
            raise TypeError("projection must be an exact relevance federation projection.")
        return cls.model_validate(
            {
                **to_json_compatible(projection.payload),
                "focus_version_id": projection.focus_version_id,
            }
        )


__all__ = (
    "MAX_RELEVANCE_FEDERATION_HTTP_CONTRIBUTIONS",
    "MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES",
    "MAX_RELEVANCE_FEDERATION_HTTP_ROUTES",
    "RelevanceAuthorizationGrantRequest",
    "RelevanceAuthorizationInspectRequest",
    "RelevanceAuthorizationListResponse",
    "RelevanceAuthorizationRevokeRequest",
    "RelevanceAuthorizationRouteResponse",
    "RelevanceFederationQueryRequest",
    "RelevanceFederationResponse",
    "RelevanceFederationResultResponse",
)


class RelevanceReindexRequest(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    confirmation_digest: Sha256Digest
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def require_confirmation(cls, value: object) -> object:
        return _require_exact_boolean_true(value, field_name="confirmed")


class RelevanceIndexResponse(_ClosedHttpModel):
    source_plugin_id: CanonicalIdentifier
    owner_plugin_id: CanonicalIdentifier | None
    embedding_provider_id: CanonicalIdentifier | None
    embedding_model_id: str | None = Field(max_length=255)
    external_egress: StrictBool
    state: Literal[
        "unavailable",
        "permission_needed",
        "needs_reindex",
        "not_indexed",
        "ready",
        "preparing",
        "indexing",
        "finalizing",
        "settling",
        "outcome_unknown",
    ]
    needs_reindex: StrictBool
    target_key: Sha256Digest | None
    confirmation_digest: Sha256Digest | None
    job_id: str | None = Field(max_length=36)
    completed_revisions: int | None = Field(ge=0)
    total_revisions: int | None = Field(ge=0)
    can_reindex: StrictBool


class RelevanceIndexListResponse(_ClosedHttpModel):
    indexes: list[RelevanceIndexResponse] = Field(max_length=256)
