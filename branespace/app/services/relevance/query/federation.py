from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_RESULTS,
    RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID,
    RELEVANCE_QUERY_SCHEMA_VERSION,
    RelevanceQueryResponse,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

RELEVANCE_FEDERATION_ALGORITHM_ID = "relevance.federation.ordinal_rrf_k60.v1"
RELEVANCE_FEDERATION_RANK_CONSTANT = 60
MAX_RELEVANCE_FEDERATION_LANES = 64
MAX_RELEVANCE_FEDERATION_PROVENANCE_ITEMS = (
    MAX_RELEVANCE_FEDERATION_LANES * MAX_RELEVANCE_QUERY_RESULTS
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_ALGORITHM_SPEC = {
    "algorithm_id": RELEVANCE_FEDERATION_ALGORITHM_ID,
    "schema_version": 1,
    "input": "provider_local_ordinal_rank",
    "fusion": "reciprocal_rank",
    "rank_constant": RELEVANCE_FEDERATION_RANK_CONSTANT,
    "grouping": "exact_presentable_target_version",
    "lane_vote": "best_provider_rank_per_presentable_target",
    "tie_break": "best_provider_rank_then_canonical_result_identity",
    "raw_provider_scores": "not_compared",
}
RELEVANCE_FEDERATION_ALGORITHM_DIGEST = (
    "sha256:" + hashlib.sha256(canonical_json_bytes(_ALGORITHM_SPEC)).hexdigest()
)


class RelevanceFederationError(ValueError):
    """Raised when validated lane outcomes cannot form one closed federation."""


class RelevanceFederationState(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class RelevanceFederationLaneKind(StrEnum):
    PARTICIPATING = "participating"
    NONPARTICIPATING = "nonparticipating"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RelevanceFederationDiscoveryFailure:
    """A source whose selected relevance route could not be discovered."""

    source_plugin_id: str
    failure_code: str

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        _identifier("failure_code", self.failure_code)

    def value(self) -> dict[str, object]:
        return {
            "source_plugin_id": self.source_plugin_id,
            "failure_code": self.failure_code,
        }


@dataclass(frozen=True, slots=True)
class RelevanceFederationRoute:
    """Public-safe identity for one selected source-authority relevance route."""

    source_plugin_id: str
    authority_id: str
    authority_mode_id: str
    route_kind: RelevanceRouteKind
    route_coordinate_digest: str
    request_route_digest: str | None = None

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        _identifier("authority_mode_id", self.authority_mode_id)
        authority_plugin_id, authority_mode_id = _authority_id(self.authority_id)
        if (
            authority_plugin_id != self.source_plugin_id
            or authority_mode_id != self.authority_mode_id
        ):
            raise RelevanceFederationError(
                "authority_id must match the route source plugin and authority mode."
            )
        try:
            route_kind = (
                self.route_kind
                if type(self.route_kind) is RelevanceRouteKind
                else RelevanceRouteKind(self.route_kind)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceFederationError("route_kind must be a relevance route kind.") from exc
        object.__setattr__(self, "route_kind", route_kind)
        _digest("route_coordinate_digest", self.route_coordinate_digest)
        if route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
            if self.request_route_digest is not None:
                raise RelevanceFederationError(
                    "a nonparticipating federation route cannot carry a request-route digest."
                )
        elif self.request_route_digest is not None:
            _digest("request_route_digest", self.request_route_digest)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.source_plugin_id, self.authority_id, self.authority_mode_id)

    def value(self) -> dict[str, object]:
        value: dict[str, object] = {
            "source_plugin_id": self.source_plugin_id,
            "authority_id": self.authority_id,
            "authority_mode_id": self.authority_mode_id,
            "route_kind": self.route_kind.value,
            "route_coordinate_digest": self.route_coordinate_digest,
        }
        if self.request_route_digest is not None:
            value["request_route_digest"] = self.request_route_digest
        return value


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceFederationLaneOutcome:
    """One already validated route outcome supplied to ordinal federation."""

    route: RelevanceFederationRoute
    response: RelevanceQueryResponse | None = field(default=None, repr=False)
    failure_code: str | None = None

    def __post_init__(self) -> None:
        if type(self.route) is not RelevanceFederationRoute:
            raise RelevanceFederationError("lane route must be a federation route.")
        if self.route.route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
            if self.response is not None or self.failure_code is not None:
                raise RelevanceFederationError(
                    "a nonparticipating lane cannot carry a response or failure."
                )
            return
        if (self.response is None) == (self.failure_code is None):
            raise RelevanceFederationError(
                "a participating route must carry exactly one response or failure."
            )
        if self.response is not None:
            if type(self.response) is not RelevanceQueryResponse:
                raise RelevanceFederationError(
                    "lane response must be an already validated relevance response."
                )
            if self.route.request_route_digest is None or (
                self.response.payload["route_digest"] != self.route.request_route_digest
            ):
                raise RelevanceFederationError(
                    "lane response does not match its selected relevance route."
                )
        else:
            _identifier("failure_code", self.failure_code)

    @property
    def kind(self) -> RelevanceFederationLaneKind:
        if self.route.route_kind is RelevanceRouteKind.NOT_PARTICIPATING:
            return RelevanceFederationLaneKind.NONPARTICIPATING
        if self.response is None:
            return RelevanceFederationLaneKind.FAILED
        return RelevanceFederationLaneKind.PARTICIPATING


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceFederationProjection:
    """Closed, immutable ``relevance.federation.v1`` public projection."""

    state: RelevanceFederationState
    result_limit: int
    participating_routes: tuple[Mapping[str, Any], ...] = field(repr=False)
    nonparticipating_routes: tuple[Mapping[str, Any], ...] = field(repr=False)
    failed_routes: tuple[Mapping[str, Any], ...] = field(repr=False)
    incomplete_routes: tuple[Mapping[str, Any], ...] = field(repr=False)
    results: tuple[Mapping[str, Any], ...] = field(repr=False)
    payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.state) is not RelevanceFederationState:
            raise RelevanceFederationError("federation state is invalid.")
        _result_limit(self.result_limit)
        for field_name in (
            "participating_routes",
            "nonparticipating_routes",
            "failed_routes",
            "incomplete_routes",
            "results",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, tuple) or not all(isinstance(item, Mapping) for item in value):
                raise RelevanceFederationError(f"{field_name} must be a tuple of projections.")
            object.__setattr__(self, field_name, tuple(freeze_json_like(item) for item in value))

        payload = {
            "schema_id": RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID,
            "schema_version": RELEVANCE_QUERY_SCHEMA_VERSION,
            "algorithm": {
                "algorithm_id": RELEVANCE_FEDERATION_ALGORITHM_ID,
                "algorithm_digest": RELEVANCE_FEDERATION_ALGORITHM_DIGEST,
                "rank_constant": RELEVANCE_FEDERATION_RANK_CONSTANT,
                "score_policy": "provider_scores_not_compared",
            },
            "state": self.state.value,
            "result_limit": self.result_limit,
            "routes": {
                "participating": list(self.participating_routes),
                "nonparticipating": list(self.nonparticipating_routes),
                "failed": list(self.failed_routes),
                "incomplete": list(self.incomplete_routes),
            },
            "results": list(self.results),
        }
        object.__setattr__(self, "payload", freeze_json_like(payload))


@dataclass(slots=True)
class _Candidate:
    identity: tuple[object, ...]
    representative: Mapping[str, Any]
    representative_key: tuple[object, ...]
    reciprocal_rank: Fraction
    contributions: list[Mapping[str, Any]]
    best_provider_rank: int


def federate_relevance_lanes(
    lanes: Iterable[RelevanceFederationLaneOutcome],
    *,
    max_results: int,
) -> RelevanceFederationProjection:
    """Fuse validated lane responses without comparing provider score values."""

    result_limit = _result_limit(max_results)
    lane_snapshot = _lanes(lanes)
    ordered_lanes = tuple(sorted(lane_snapshot, key=lambda item: item.route.key))

    participating: list[Mapping[str, Any]] = []
    nonparticipating: list[Mapping[str, Any]] = []
    failed: list[Mapping[str, Any]] = []
    incomplete: list[Mapping[str, Any]] = []
    candidates: dict[tuple[object, ...], _Candidate] = {}

    for lane in ordered_lanes:
        if lane.kind is RelevanceFederationLaneKind.NONPARTICIPATING:
            nonparticipating.append(lane.route.value())
            continue
        if lane.kind is RelevanceFederationLaneKind.FAILED:
            failed.append({**lane.route.value(), "failure_code": lane.failure_code})
            continue

        response = lane.response
        assert response is not None
        route_projection = _participating_route_value(lane.route, response)
        participating.append(route_projection)
        if not _response_is_complete(response):
            incomplete.append(route_projection)
        _collect_candidates(candidates, route=lane.route, response=response)

    ordered_candidates = sorted(
        candidates.values(),
        key=lambda item: (-item.reciprocal_rank, item.best_provider_rank, item.identity),
    )
    results = tuple(
        _candidate_value(candidate, rank=rank)
        for rank, candidate in enumerate(ordered_candidates[:result_limit], start=1)
    )
    state = _federation_state(
        lane_count=len(ordered_lanes),
        participating_count=len(participating),
        nonparticipating_count=len(nonparticipating),
        failed_count=len(failed),
        incomplete_count=len(incomplete),
    )
    return RelevanceFederationProjection(
        state=state,
        result_limit=result_limit,
        participating_routes=tuple(participating),
        nonparticipating_routes=tuple(nonparticipating),
        failed_routes=tuple(failed),
        incomplete_routes=tuple(incomplete),
        results=results,
    )


def include_relevance_discovery_failures(
    projection: RelevanceFederationProjection,
    failures: Iterable[RelevanceFederationDiscoveryFailure],
) -> RelevanceFederationProjection:
    """Add coordinate-free discovery failures to an already closed federation."""

    if type(projection) is not RelevanceFederationProjection:
        raise RelevanceFederationError("projection must be an exact relevance federation.")
    try:
        failure_snapshot = tuple(failures)
    except TypeError as exc:
        raise RelevanceFederationError("discovery failures must be iterable.") from exc
    if not all(type(item) is RelevanceFederationDiscoveryFailure for item in failure_snapshot):
        raise RelevanceFederationError(
            "discovery failures must contain exact discovery-failure values."
        )
    if not failure_snapshot:
        return projection

    resolved_route_sources = tuple(
        item["source_plugin_id"]
        for routes in (
            projection.participating_routes,
            projection.nonparticipating_routes,
            projection.failed_routes,
        )
        for item in routes
    )
    discovery_sources = tuple(item.source_plugin_id for item in failure_snapshot)
    all_sources = (*resolved_route_sources, *discovery_sources)
    if len(all_sources) > MAX_RELEVANCE_FEDERATION_LANES:
        raise RelevanceFederationError("federation exceeds its route bound.")
    if len(set(all_sources)) != len(all_sources):
        raise RelevanceFederationError("federation contains duplicate source-plugin routes.")

    failed_routes = tuple(
        sorted(
            (
                *projection.failed_routes,
                *(item.value() for item in failure_snapshot),
            ),
            key=lambda item: (
                item["source_plugin_id"],
                item.get("authority_id", ""),
                item.get("authority_mode_id", ""),
            ),
        )
    )
    return RelevanceFederationProjection(
        state=(
            RelevanceFederationState.PARTIAL
            if projection.participating_routes
            else RelevanceFederationState.UNAVAILABLE
        ),
        result_limit=projection.result_limit,
        participating_routes=projection.participating_routes,
        nonparticipating_routes=projection.nonparticipating_routes,
        failed_routes=failed_routes,
        incomplete_routes=projection.incomplete_routes,
        results=projection.results,
    )


def _lanes(
    lanes: Iterable[RelevanceFederationLaneOutcome],
) -> tuple[RelevanceFederationLaneOutcome, ...]:
    try:
        snapshot = tuple(lanes)
    except TypeError as exc:
        raise RelevanceFederationError("lanes must be iterable.") from exc
    if len(snapshot) > MAX_RELEVANCE_FEDERATION_LANES:
        raise RelevanceFederationError("federation exceeds its route bound.")
    if not all(type(item) is RelevanceFederationLaneOutcome for item in snapshot):
        raise RelevanceFederationError("lanes must contain validated lane outcomes.")
    keys = tuple(item.route.key for item in snapshot)
    if len(set(keys)) != len(keys):
        raise RelevanceFederationError("federation contains duplicate source-authority routes.")
    return snapshot


def _collect_candidates(
    candidates: dict[tuple[object, ...], _Candidate],
    *,
    route: RelevanceFederationRoute,
    response: RelevanceQueryResponse,
) -> None:
    trace = response.payload["provider_trace"]
    lane_claims: dict[tuple[object, ...], list[Mapping[str, Any]]] = {}
    for claim in response.claims:
        lane_claims.setdefault(_presentable_target_identity(claim), []).append(claim)

    for identity, grouped_claims in lane_claims.items():
        ordered_claims = tuple(sorted(grouped_claims, key=_representative_key))
        representative = ordered_claims[0]
        provider_rank = representative["rank"]
        # One lane casts one ordinal vote for a presentable target. Retain the
        # lane's deterministic representative claim as provenance; additional
        # same-lane facet claims neither increase RRF weight nor create extra
        # public contribution objects.
        contributions = [_contribution_value(route=route, trace=trace, claim=representative)]
        candidate = candidates.get(identity)
        reciprocal_rank = Fraction(
            1,
            RELEVANCE_FEDERATION_RANK_CONSTANT + provider_rank,
        )
        if candidate is None:
            candidates[identity] = _Candidate(
                identity=identity,
                representative=representative,
                representative_key=_representative_key(representative),
                reciprocal_rank=reciprocal_rank,
                contributions=contributions,
                best_provider_rank=provider_rank,
            )
            continue
        candidate.reciprocal_rank += reciprocal_rank
        candidate.contributions.extend(contributions)
        if len(candidate.contributions) > MAX_RELEVANCE_FEDERATION_PROVENANCE_ITEMS:
            raise RelevanceFederationError("federated result exceeds its provenance bound.")
        representative_key = _representative_key(representative)
        if representative_key < candidate.representative_key:
            candidate.representative = representative
            candidate.representative_key = representative_key
        candidate.best_provider_rank = min(candidate.best_provider_rank, provider_rank)


def _contribution_value(
    *,
    route: RelevanceFederationRoute,
    trace: Mapping[str, Any],
    claim: Mapping[str, Any],
) -> Mapping[str, Any]:
    return {
        "route": route.value(),
        "provider": {
            "provider_id": trace["provider_id"],
            "provider_plugin_id": trace["provider_plugin_id"],
            "provider_class": trace["provider_class"],
            "provider_runtime_artifact_digest": trace["provider_runtime_artifact_digest"],
            "algorithm_id": trace["algorithm_id"],
            "algorithm_digest": trace["algorithm_digest"],
            "corpus_id": trace["corpus_id"],
            "index_generation": trace["index_generation"],
            "ranking_space_id": trace["ranking_space_id"],
            "ranking_space_digest": trace["ranking_space_digest"],
            "rerank_rule_digest": trace["rerank_rule_digest"],
        },
        "provider_rank": claim["rank"],
        **({"score_details": dict(claim["score"])} if "score" in claim else {}),
        "target": dict(claim["target"]),
        "facet": dict(claim["facet"]),
        "presentable_parent": dict(claim["presentable_parent"]),
        "source_lineage": [
            {"relation_type_id": item["relation_type_id"], "source": dict(item["source"])}
            for item in claim["source_lineage"]
        ],
        "evidence": dict(claim["evidence"]),
        "basis": dict(claim["basis"]),
    }


def _candidate_value(candidate: _Candidate, *, rank: int) -> Mapping[str, Any]:
    claim = candidate.representative
    contributions = sorted(
        candidate.contributions,
        key=lambda item: (
            item["route"]["source_plugin_id"],
            item["route"]["authority_id"],
            item["provider"]["provider_id"],
            item["provider_rank"],
            _claim_projection_identity(item),
        ),
    )
    return {
        "rank": rank,
        "target": dict(claim["target"]),
        "facet": dict(claim["facet"]),
        "presentable_parent": dict(claim["presentable_parent"]),
        "source_lineage": [
            {"relation_type_id": item["relation_type_id"], "source": dict(item["source"])}
            for item in claim["source_lineage"]
        ],
        "contributions": contributions,
    }


def _presentable_target_identity(claim: Mapping[str, Any]) -> tuple[object, ...]:
    parent = claim["presentable_parent"]
    return (
        parent["authority_id"],
        parent["brane_type_id"],
        parent["brane_id"],
        parent["version_brane_type_id"],
        parent["version_brane_id"],
    )


def _representative_key(claim: Mapping[str, Any]) -> tuple[object, ...]:
    return (claim["rank"], _claim_projection_identity(claim))


def _claim_projection_identity(claim: Mapping[str, Any]) -> str:
    projection = {
        "target": claim["target"],
        "facet": claim["facet"],
        "presentable_parent": claim["presentable_parent"],
        "source_lineage": list(claim["source_lineage"]),
    }
    return hashlib.sha256(canonical_json_bytes(projection)).hexdigest()


def _participating_route_value(
    route: RelevanceFederationRoute,
    response: RelevanceQueryResponse,
) -> Mapping[str, Any]:
    trace = response.payload["provider_trace"]
    return {
        **route.value(),
        "operation_id": response.payload["operation_id"],
        "provider_id": trace["provider_id"],
        "state": response.payload["state"],
        "coverage": response.payload["coverage"],
        "freshness": response.payload["freshness"],
        "corpus_revision": response.payload["corpus_revision"],
        "indexed_through_revision": response.payload["indexed_through_revision"],
        "claim_count": len(response.claims),
    }


def _response_is_complete(response: RelevanceQueryResponse) -> bool:
    return (
        response.payload["state"] == "ready"
        and response.payload["coverage"] == "complete"
        and response.payload["freshness"] == "current"
    )


def _federation_state(
    *,
    lane_count: int,
    participating_count: int,
    nonparticipating_count: int,
    failed_count: int,
    incomplete_count: int,
) -> RelevanceFederationState:
    if lane_count == 0 or (
        participating_count == lane_count
        and nonparticipating_count == 0
        and failed_count == 0
        and incomplete_count == 0
    ):
        return RelevanceFederationState.COMPLETE
    if participating_count:
        return RelevanceFederationState.PARTIAL
    return RelevanceFederationState.UNAVAILABLE


def _result_limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_RELEVANCE_QUERY_RESULTS:
        raise RelevanceFederationError(
            f"max_results must be between 1 and {MAX_RELEVANCE_QUERY_RESULTS}."
        )
    return value


def _identifier(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or len(value.encode("ascii", errors="ignore")) > 255
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise RelevanceFederationError(f"{field_name} must be a canonical identifier.")
    return value


def _authority_id(value: object) -> tuple[str, str]:
    if type(value) is not str:
        raise RelevanceFederationError("authority_id must be an authority-qualified identity.")
    coordinates = value.split("/")
    if len(coordinates) != 2:
        raise RelevanceFederationError("authority_id must be an authority-qualified identity.")
    try:
        return (
            _identifier("authority_id.plugin_id", coordinates[0]),
            _identifier("authority_id.mode_id", coordinates[1]),
        )
    except RelevanceFederationError as exc:
        raise RelevanceFederationError(
            "authority_id must be an authority-qualified identity."
        ) from exc


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise RelevanceFederationError(f"{field_name} must be a sha256 digest.")
    return value


__all__ = (
    "MAX_RELEVANCE_FEDERATION_LANES",
    "MAX_RELEVANCE_FEDERATION_PROVENANCE_ITEMS",
    "RELEVANCE_FEDERATION_ALGORITHM_DIGEST",
    "RELEVANCE_FEDERATION_ALGORITHM_ID",
    "RELEVANCE_FEDERATION_RANK_CONSTANT",
    "RelevanceFederationError",
    "RelevanceFederationDiscoveryFailure",
    "RelevanceFederationLaneKind",
    "RelevanceFederationLaneOutcome",
    "RelevanceFederationProjection",
    "RelevanceFederationRoute",
    "RelevanceFederationState",
    "federate_relevance_lanes",
    "include_relevance_discovery_failures",
)
