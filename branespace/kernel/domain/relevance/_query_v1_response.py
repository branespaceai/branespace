from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like

from ._query_v1_primitives import (
    _BASIS_FIELDS,
    _BRANE_REF_FIELDS,
    _CANONICAL_DECIMAL_PATTERN,
    _CLAIM_FIELDS,
    _CLAIM_REQUIRED_FIELDS,
    _EVIDENCE_FIELDS,
    _FACET_FIELDS,
    _LINEAGE_FIELDS,
    _PROVIDER_TRACE_FIELDS,
    _RANKING_FIELDS,
    _RESPONSE_FIELDS,
    _SCORE_FIELDS,
    MAX_RELEVANCE_QUERY_LINEAGE_ITEMS,
    MAX_RELEVANCE_QUERY_RESPONSE_BYTES,
    MAX_RELEVANCE_QUERY_RESULTS,
    MAX_RELEVANCE_QUERY_SCORE_CHARACTERS,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_COVERAGE_STATES,
    RELEVANCE_QUERY_FRESHNESS_STATES,
    RELEVANCE_QUERY_PROVIDER_STATES,
    RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
    RelevanceQueryContractValidationError,
    _authority_id,
    _bounded_sequence,
    _brane_id,
    _canonical_byte_limit,
    _digest,
    _enum,
    _exact_fields,
    _identifier,
    _json_object,
    _nonnegative_bounded_integer,
    _positive_bounded_integer,
    _schema,
    _uuid,
)
from ._query_v1_request import RelevanceQueryRequest


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_relevance_query_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> RelevanceQueryResponse:
        return cls(payload)

    @property
    def claims(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["claims"])

    @property
    def proves_no_match(self) -> bool:
        """A raw provider response is never independently sufficient proof."""

        return False

    def reports_complete_current_zero_results_for(
        self,
        request: RelevanceQueryRequest,
    ) -> bool:
        """Report structural exchange state, never live host proof."""

        validate_relevance_query_response_for_request(request, self)
        return (
            self.payload["state"] == "ready"
            and self.payload["coverage"] == "complete"
            and self.payload["freshness"] == "current"
            and not self.claims
        )


def validate_relevance_query_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "relevance query response")
    _exact_fields(value, _RESPONSE_FIELDS, "relevance query response")
    _schema(value, schema_id=RELEVANCE_QUERY_RESPONSE_SCHEMA_ID, field_name="response")
    _uuid("operation_id", value["operation_id"])
    _digest("route_digest", value["route_digest"])
    state = _enum("state", value["state"], RELEVANCE_QUERY_PROVIDER_STATES)
    coverage = _enum("coverage", value["coverage"], RELEVANCE_QUERY_COVERAGE_STATES)
    freshness = _enum("freshness", value["freshness"], RELEVANCE_QUERY_FRESHNESS_STATES)
    corpus_revision = _nonnegative_bounded_integer("corpus_revision", value["corpus_revision"])
    indexed_through = _nonnegative_bounded_integer(
        "indexed_through_revision", value["indexed_through_revision"]
    )
    if indexed_through > corpus_revision:
        raise RelevanceQueryContractValidationError(
            "indexed_through_revision must not exceed corpus_revision."
        )
    _validate_coverage_freshness(
        state=state,
        coverage=coverage,
        freshness=freshness,
        corpus_revision=corpus_revision,
        indexed_through_revision=indexed_through,
    )
    trace = _validate_provider_trace(value["provider_trace"])
    claims = _bounded_sequence(
        value["claims"],
        "relevance query claims",
        maximum=MAX_RELEVANCE_QUERY_RESULTS,
    )
    if state in {"indexing", "unavailable"} and claims:
        raise RelevanceQueryContractValidationError(
            "indexing and unavailable relevance responses cannot contain claims."
        )
    seen_claims: set[tuple[str, ...]] = set()
    for expected_rank, claim_value in enumerate(claims, start=1):
        claim = _validate_claim(
            claim_value,
            trace=trace,
            corpus_revision=corpus_revision,
            indexed_through_revision=indexed_through,
            coverage=coverage,
            freshness=freshness,
        )
        if claim["rank"] != expected_rank:
            raise RelevanceQueryContractValidationError(
                "relevance query claims must use contiguous provider-local rank order."
            )
        identity = (
            *_brane_ref_identity(claim["target"]),
            claim["facet"]["source_plugin_id"],
            claim["facet"]["facet_id"],
            claim["facet"]["facet_declaration_digest"],
        )
        if identity in seen_claims:
            raise RelevanceQueryContractValidationError(
                "relevance query claims contain duplicate target-version facets."
            )
        seen_claims.add(identity)
    _canonical_byte_limit(
        value,
        maximum=MAX_RELEVANCE_QUERY_RESPONSE_BYTES,
        field_name="response",
    )
    return freeze_json_like(value)


def validate_relevance_query_response_for_request(
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
) -> None:
    if type(request) is not RelevanceQueryRequest:
        raise RelevanceQueryContractValidationError("request must be a RelevanceQueryRequest.")
    if type(response) is not RelevanceQueryResponse:
        raise RelevanceQueryContractValidationError("response must be a RelevanceQueryResponse.")
    if response.payload["operation_id"] != request.payload["operation_id"]:
        raise RelevanceQueryContractValidationError(
            "relevance query response operation does not match the request."
        )
    route = request.payload["route"]
    if response.payload["route_digest"] != route["route_digest"]:
        raise RelevanceQueryContractValidationError(
            "relevance query response route does not match the request."
        )
    if response.payload["corpus_revision"] != route["corpus_revision"]:
        raise RelevanceQueryContractValidationError(
            "relevance query response corpus revision does not match the sealed route."
        )
    trace = response.payload["provider_trace"]
    exact_trace_fields = {
        "authority_id": "authority_id",
        "provider_id": "provider_id",
        "provider_plugin_id": "provider_plugin_id",
        "provider_class": "provider_class",
        "provider_runtime_artifact_digest": "provider_runtime_artifact_digest",
        "contract_id": "contract_id",
        "contract_digest": "contract_digest",
        "corpus_id": "corpus_id",
    }
    for trace_field, route_field in exact_trace_fields.items():
        if trace[trace_field] != route[route_field]:
            raise RelevanceQueryContractValidationError(
                "relevance query response provider trace does not match the sealed route."
            )
    ranking = route["ranking"]
    if any(trace[field_name] != ranking[field_name] for field_name in _RANKING_FIELDS):
        raise RelevanceQueryContractValidationError(
            "relevance query response ranking trace does not match the sealed route."
        )
    if len(response.claims) > request.payload["max_results"]:
        raise RelevanceQueryContractValidationError(
            "relevance query response exceeds the requested result bound."
        )
    eligible = {
        (
            item["source_plugin_id"],
            item["brane_type_id"],
            item["version_brane_type_id"],
            item["facet_id"],
            item["facet_declaration_digest"],
        )
        for item in request.target_classes
    }
    for claim in response.claims:
        if claim["target"]["authority_id"] != route["authority_id"]:
            raise RelevanceQueryContractValidationError(
                "relevance query response contains a foreign target authority."
            )
        lineage_references = (
            claim["presentable_parent"],
            *(item["source"] for item in claim["source_lineage"]),
        )
        if any(
            reference["authority_id"] != route["authority_id"] for reference in lineage_references
        ):
            raise RelevanceQueryContractValidationError(
                "relevance query response contains foreign source-lineage authority."
            )
        claim_class = (
            claim["facet"]["source_plugin_id"],
            claim["target"]["brane_type_id"],
            claim["target"]["version_brane_type_id"],
            claim["facet"]["facet_id"],
            claim["facet"]["facet_declaration_digest"],
        )
        if claim_class not in eligible:
            raise RelevanceQueryContractValidationError(
                "relevance query response contains an ineligible target class or facet."
            )


def _validate_provider_trace(value: Any) -> Mapping[str, Any]:
    trace = _json_object(value, "relevance query provider trace")
    _exact_fields(trace, _PROVIDER_TRACE_FIELDS, "relevance query provider trace")
    _authority_id("provider_trace.authority_id", trace["authority_id"])
    for field_name in (
        "provider_id",
        "provider_plugin_id",
        "provider_class",
        "algorithm_id",
        "corpus_id",
        "ranking_space_id",
    ):
        _identifier(f"provider_trace.{field_name}", trace[field_name])
    for field_name in (
        "provider_runtime_artifact_digest",
        "contract_digest",
        "algorithm_digest",
        "ranking_space_digest",
        "rerank_rule_digest",
    ):
        _digest(f"provider_trace.{field_name}", trace[field_name])
    if trace["contract_id"] != RELEVANCE_QUERY_CONTRACT_ID:
        raise RelevanceQueryContractValidationError(
            "relevance query provider trace contract_id is unsupported."
        )
    if trace["contract_digest"] != RELEVANCE_QUERY_CONTRACT_DIGEST:
        raise RelevanceQueryContractValidationError(
            "relevance query provider trace contract_digest is unsupported."
        )
    _nonnegative_bounded_integer("provider_trace.index_generation", trace["index_generation"])
    return trace


def _validate_claim(
    value: Any,
    *,
    trace: Mapping[str, Any],
    corpus_revision: int,
    indexed_through_revision: int,
    coverage: str,
    freshness: str,
) -> Mapping[str, Any]:
    claim = _json_object(value, "relevance query claim")
    if frozenset(claim) - _CLAIM_FIELDS or _CLAIM_REQUIRED_FIELDS - frozenset(claim):
        raise RelevanceQueryContractValidationError("relevance query claim fields are invalid.")
    _positive_bounded_integer("claim.rank", claim["rank"], maximum=MAX_RELEVANCE_QUERY_RESULTS)
    _validate_brane_ref(claim["target"], field_name="claim.target")
    _validate_facet(claim["facet"])
    _validate_brane_ref(claim["presentable_parent"], field_name="claim.presentable_parent")
    lineage = _bounded_sequence(
        claim["source_lineage"],
        "claim.source_lineage",
        maximum=MAX_RELEVANCE_QUERY_LINEAGE_ITEMS,
    )
    if not lineage and not (
        claim["target"]["brane_id"] == claim["target"]["version_brane_id"]
        and claim["target"]["brane_type_id"] == claim["target"]["version_brane_type_id"]
        and claim["target"] == claim["presentable_parent"]
    ):
        raise RelevanceQueryContractValidationError(
            "relevance query claim source_lineage must not be empty."
        )
    lineage_sources: list[Mapping[str, Any]] = []
    for link in lineage:
        lineage_sources.append(_validate_lineage_link(link)["source"])
    lineage_identities = tuple(_brane_ref_identity(source) for source in lineage_sources)
    if len(set(lineage_identities)) != len(lineage_identities):
        raise RelevanceQueryContractValidationError(
            "relevance query claim source_lineage contains duplicate source versions."
        )
    parent_identity = _brane_ref_identity(claim["presentable_parent"])
    if parent_identity not in {
        _brane_ref_identity(claim["target"]),
        *lineage_identities,
    }:
        raise RelevanceQueryContractValidationError(
            "relevance query claim presentable_parent is outside its source lineage."
        )
    _validate_evidence(claim["evidence"])
    _validate_basis(
        claim["basis"],
        trace=trace,
        corpus_revision=corpus_revision,
        indexed_through_revision=indexed_through_revision,
        coverage=coverage,
        freshness=freshness,
    )
    if "score" in claim:
        _validate_score(claim["score"], trace=trace)
    if "context_match" in claim:
        _validate_brane_ref(claim["context_match"], field_name="claim.context_match")
    if "priority" in claim:
        _score_decimal(claim["priority"])
    return claim


def _validate_brane_ref(value: Any, *, field_name: str) -> Mapping[str, Any]:
    reference = _json_object(value, field_name)
    _exact_fields(reference, _BRANE_REF_FIELDS, field_name)
    _authority_id(f"{field_name}.authority_id", reference["authority_id"])
    _identifier(f"{field_name}.brane_type_id", reference["brane_type_id"])
    _brane_id(f"{field_name}.brane_id", reference["brane_id"])
    _identifier(
        f"{field_name}.version_brane_type_id",
        reference["version_brane_type_id"],
    )
    _brane_id(f"{field_name}.version_brane_id", reference["version_brane_id"])
    return reference


def _validate_facet(value: Any) -> Mapping[str, Any]:
    facet = _json_object(value, "claim facet")
    _exact_fields(facet, _FACET_FIELDS, "claim facet")
    _identifier("claim.facet.source_plugin_id", facet["source_plugin_id"])
    _identifier("claim.facet.facet_id", facet["facet_id"])
    _digest("claim.facet.facet_declaration_digest", facet["facet_declaration_digest"])
    return facet


def _validate_lineage_link(value: Any) -> Mapping[str, Any]:
    link = _json_object(value, "claim source lineage link")
    _exact_fields(link, _LINEAGE_FIELDS, "claim source lineage link")
    _identifier("claim.source_lineage.relation_type_id", link["relation_type_id"])
    _validate_brane_ref(link["source"], field_name="claim.source_lineage.source")
    return link


def _brane_ref_identity(value: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        value["authority_id"],
        value["brane_type_id"],
        value["brane_id"],
        value["version_brane_type_id"],
        value["version_brane_id"],
    )


def _validate_evidence(value: Any) -> Mapping[str, Any]:
    evidence = _json_object(value, "claim evidence")
    _exact_fields(evidence, _EVIDENCE_FIELDS, "claim evidence")
    _identifier("claim.evidence.evidence_type_id", evidence["evidence_type_id"])
    _digest("claim.evidence.evidence_digest", evidence["evidence_digest"])
    return evidence


def _validate_basis(
    value: Any,
    *,
    trace: Mapping[str, Any],
    corpus_revision: int,
    indexed_through_revision: int,
    coverage: str,
    freshness: str,
) -> Mapping[str, Any]:
    basis = _json_object(value, "claim basis")
    _exact_fields(basis, _BASIS_FIELDS, "claim basis")
    _identifier("claim.basis.provider_id", basis["provider_id"])
    _digest("claim.basis.algorithm_digest", basis["algorithm_digest"])
    _identifier("claim.basis.corpus_id", basis["corpus_id"])
    _nonnegative_bounded_integer("claim.basis.index_generation", basis["index_generation"])
    _digest("claim.basis.ranking_space_digest", basis["ranking_space_digest"])
    _nonnegative_bounded_integer("claim.basis.corpus_revision", basis["corpus_revision"])
    _nonnegative_bounded_integer(
        "claim.basis.indexed_through_revision", basis["indexed_through_revision"]
    )
    _enum("claim.basis.coverage", basis["coverage"], RELEVANCE_QUERY_COVERAGE_STATES)
    _enum("claim.basis.freshness", basis["freshness"], RELEVANCE_QUERY_FRESHNESS_STATES)
    expected = {
        "provider_id": trace["provider_id"],
        "algorithm_digest": trace["algorithm_digest"],
        "corpus_id": trace["corpus_id"],
        "index_generation": trace["index_generation"],
        "ranking_space_digest": trace["ranking_space_digest"],
        "corpus_revision": corpus_revision,
        "indexed_through_revision": indexed_through_revision,
        "coverage": coverage,
        "freshness": freshness,
    }
    if basis != expected:
        raise RelevanceQueryContractValidationError(
            "relevance query claim basis does not match the response generation."
        )
    return basis


def _score_decimal(raw_value: Any) -> None:
    if (
        type(raw_value) is not str
        or len(raw_value) > MAX_RELEVANCE_QUERY_SCORE_CHARACTERS
        or _CANONICAL_DECIMAL_PATTERN.fullmatch(raw_value) is None
        or raw_value == "-0"
    ):
        raise RelevanceQueryContractValidationError(
            "relevance query score value must be a bounded canonical decimal string."
        )


def _validate_score(value: Any, *, trace: Mapping[str, Any]) -> Mapping[str, Any]:
    score = _json_object(value, "claim score")
    if frozenset(score) not in (_SCORE_FIELDS, _SCORE_FIELDS | {"metric"}):
        raise RelevanceQueryContractValidationError("claim score fields are invalid.")
    _score_decimal(score["value"])
    if "metric" in score:
        if score["metric"] != "cosine_similarity":
            raise RelevanceQueryContractValidationError("claim score metric is unsupported.")
        if not Decimal(-1) <= Decimal(score["value"]) <= Decimal(1):
            raise RelevanceQueryContractValidationError("cosine similarity must be in [-1, 1].")
    _identifier("claim.score.ranking_space_id", score["ranking_space_id"])
    _digest("claim.score.ranking_space_digest", score["ranking_space_digest"])
    _identifier("claim.score.score_semantics_id", score["score_semantics_id"])
    _digest("claim.score.score_semantics_digest", score["score_semantics_digest"])
    if (
        score["ranking_space_id"] != trace["ranking_space_id"]
        or score["ranking_space_digest"] != trace["ranking_space_digest"]
    ):
        raise RelevanceQueryContractValidationError(
            "relevance query score is not tied to the provider ranking space."
        )
    return score


def _validate_coverage_freshness(
    *,
    state: str,
    coverage: str,
    freshness: str,
    corpus_revision: int,
    indexed_through_revision: int,
) -> None:
    if coverage == "complete":
        if indexed_through_revision != corpus_revision or freshness != "current":
            raise RelevanceQueryContractValidationError(
                "complete coverage requires a current index through the corpus revision."
            )
    elif coverage == "lagging":
        if indexed_through_revision >= corpus_revision or freshness != "stale":
            raise RelevanceQueryContractValidationError(
                "lagging coverage requires a stale index behind the corpus revision."
            )
    elif freshness != "indeterminate":
        raise RelevanceQueryContractValidationError(
            "partial coverage requires indeterminate freshness."
        )
    if state in {"indexing", "unavailable"} and coverage == "complete":
        raise RelevanceQueryContractValidationError(
            "indexing and unavailable providers cannot claim complete coverage."
        )
