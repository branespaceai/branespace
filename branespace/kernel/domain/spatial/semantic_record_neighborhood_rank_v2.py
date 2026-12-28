from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
    validate_domain_record_declaration_identity,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.spatial._rank_v2 import RankV2Validation
from branespace.kernel.domain.substrate.json_values import freeze_json_like

SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME = (
    "spatial.semantic_record_neighborhood.rank"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.spatial_semantics"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID = (
    "ai.branespace.spatial.local_lexical"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID = (
    "ai.branespace.spatial.local_lexical.semantic_record_v2"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID = (
    "spatial.semantic_record_neighborhood.rank.v2"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.request.v2"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.response.v2"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION = 2
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL = (
    "spatial.semantic_record_neighborhood.focus_batch_digest.v2"
)

MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS = 16
MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES = 64 * 1024
MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES = 32 * 1024
MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS = 256
MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES = 512 * 1024
MAX_SPATIAL_RECORD_V2_TEXT_BYTES = 2 * 1024
MAX_SPATIAL_RECORD_V2_RESULTS = 256
MAX_SPATIAL_RECORD_V2_PROVIDER_SNAPSHOT_ID_BYTES = 255
MAX_SPATIAL_RECORD_V2_SNAPSHOT_GENERATION = (1 << 63) - 1

# Filled from the exact inert steward package in plugins/core.spatial_semantics.
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST = (
    "sha256:e0ef245c90073760be51fb5bf8dd5437cbbac8cddf48ec95c3598defc075179b"
)

_COMMON_REQUEST_FIELDS = frozenset(("schema_id", "schema_version", "operation", "snapshot_id"))
_REQUEST_FIELDS = {
    "open": _COMMON_REQUEST_FIELDS | {"focus_session_id"},
    "append_focus": _COMMON_REQUEST_FIELDS
    | {
        "provider_snapshot_id",
        "snapshot_generation",
        "ordinal",
        "batch_digest",
        "focus_items",
        "final",
    },
    "rank": _COMMON_REQUEST_FIELDS
    | {"provider_snapshot_id", "snapshot_generation", "max_results", "record_items"},
    "close": _COMMON_REQUEST_FIELDS | {"provider_snapshot_id", "snapshot_generation"},
}
_COMMON_RESPONSE_FIELDS = _COMMON_REQUEST_FIELDS | {
    "provider_snapshot_id",
    "snapshot_generation",
}
_RESPONSE_FIELDS = {
    "open": _COMMON_RESPONSE_FIELDS,
    "append_focus": _COMMON_RESPONSE_FIELDS | {"ordinal", "batch_digest", "final"},
    "rank": _COMMON_RESPONSE_FIELDS | {"complete", "neighbors"},
    "close": _COMMON_RESPONSE_FIELDS | {"closed"},
}
_FOCUS_ITEM_FIELDS = frozenset(("source_message_id", "text"))
_RECORD_ITEM_FIELDS = frozenset(("record_type_id", "record_id", "revision", "text"))
_NEIGHBOR_FIELDS = frozenset(
    (
        "rank",
        "source_message_id",
        "target_record_type_id",
        "target_record_id",
        "target_revision",
        "score_micros",
    )
)


class SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(ValueError):
    """Raised when a whole-conversation semantic-record rank payload is invalid."""


_validate = RankV2Validation(
    error=SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    schema_version=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    max_generation=MAX_SPATIAL_RECORD_V2_SNAPSHOT_GENERATION,
    snapshot_id_bytes=MAX_SPATIAL_RECORD_V2_PROVIDER_SNAPSHOT_ID_BYTES,
    result_limit=MAX_SPATIAL_RECORD_V2_RESULTS,
)


@dataclass(frozen=True)
class SpatialSemanticRecordNeighborhoodRankV2Request:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_semantic_record_rank_v2_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticRecordNeighborhoodRankV2Request:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]

    @property
    def focus_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("focus_items", ()))

    @property
    def record_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("record_items", ()))


@dataclass(frozen=True)
class SpatialSemanticRecordNeighborhoodRankV2Response:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_semantic_record_rank_v2_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticRecordNeighborhoodRankV2Response:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]

    @property
    def neighbors(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("neighbors", ()))


def spatial_semantic_record_neighborhood_focus_batch_digest(
    *,
    snapshot_id: str,
    snapshot_generation: int,
    ordinal: int,
    focus_items: Any,
    final: bool,
) -> str:
    snapshot_id = _validate.canonical_uuid(snapshot_id, "snapshot_id")
    generation = _validate.generation(snapshot_generation)
    ordinal = _validate.positive_ordinal(ordinal)
    if ordinal != generation + 1:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "ordinal must be the next snapshot generation."
        )
    items = _validate_focus_items(focus_items)
    final = _validate.boolean(final, "final")
    envelope = {
        "digest_protocol": (
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL
        ),
        "snapshot_id": snapshot_id,
        "snapshot_generation": generation,
        "ordinal": ordinal,
        "focus_items": list(items),
        "final": final,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def validate_semantic_record_rank_v2_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _validate.payload(
        payload,
        "request payload",
        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        _REQUEST_FIELDS,
    )
    operation = value["operation"]

    if operation == "open":
        _validate.canonical_uuid(value["focus_session_id"], "focus_session_id")
    elif operation == "append_focus":
        _validate.provider_snapshot_id(value["provider_snapshot_id"])
        expected_digest = spatial_semantic_record_neighborhood_focus_batch_digest(
            snapshot_id=value["snapshot_id"],
            snapshot_generation=value["snapshot_generation"],
            ordinal=value["ordinal"],
            focus_items=value["focus_items"],
            final=value["final"],
        )
        if value["batch_digest"] != expected_digest:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "batch_digest does not match the exact focus batch."
            )
    elif operation == "rank":
        _validate.provider_snapshot_id(value["provider_snapshot_id"])
        if _validate.generation(value["snapshot_generation"]) < 1:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "rank request requires an accumulated focus generation."
            )
        _validate.max_results(value["max_results"])
        _validate_record_items(value["record_items"])
    else:
        _validate.provider_snapshot_id(value["provider_snapshot_id"])
        _validate.generation(value["snapshot_generation"])
    return freeze_json_like(value)


def validate_semantic_record_rank_v2_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _validate.payload(
        payload,
        "response payload",
        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        _RESPONSE_FIELDS,
    )
    operation = value["operation"]
    _validate.provider_snapshot_id(value["provider_snapshot_id"])
    generation = _validate.generation(value["snapshot_generation"])

    if operation == "open":
        if generation != 0:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "open response snapshot_generation must be zero."
            )
    elif operation == "append_focus":
        ordinal = _validate.positive_ordinal(value["ordinal"])
        if generation != ordinal:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "append_focus response generation must equal ordinal."
            )
        _validate.sha256(value["batch_digest"], "batch_digest")
        _validate.boolean(value["final"], "final")
    elif operation == "rank":
        if generation < 1:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "rank response requires an accumulated focus generation."
            )
        if _validate.boolean(value["complete"], "complete") is not True:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "rank response must declare the bounded result complete."
            )
        _validate_neighbors(value["neighbors"])
    elif _validate.boolean(value["closed"], "closed") is not True:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "close response must acknowledge closed state."
        )
    return freeze_json_like(value)


def validate_semantic_record_rank_v2_response_for_request(
    request: SpatialSemanticRecordNeighborhoodRankV2Request,
    response: SpatialSemanticRecordNeighborhoodRankV2Response,
    *,
    focus_message_ids: Iterable[str] | None = None,
) -> None:
    if response.operation != request.operation:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "response operation does not match request."
        )
    if response.payload["snapshot_id"] != request.payload["snapshot_id"]:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "response snapshot_id does not match request."
        )
    operation = request.operation
    if operation == "open":
        return
    if response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "response provider_snapshot_id does not match request."
        )
    if operation == "append_focus":
        if (
            response.payload["snapshot_generation"] != request.payload["ordinal"]
            or response.payload["ordinal"] != request.payload["ordinal"]
            or response.payload["batch_digest"] != request.payload["batch_digest"]
            or response.payload["final"] is not request.payload["final"]
        ):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "append_focus response does not acknowledge the exact batch."
            )
        return
    if response.payload["snapshot_generation"] != request.payload["snapshot_generation"]:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "response snapshot_generation does not match request."
        )
    if operation == "close":
        return
    if len(response.neighbors) > request.payload["max_results"]:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "response exceeds the requested result bound."
        )
    if focus_message_ids is None:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "rank response validation requires the sealed focus identities."
        )
    focus_ids = {_validate.canonical_uuid(value, "focus_message_id") for value in focus_message_ids}
    records = {
        (item["record_type_id"], item["record_id"]): item["revision"]
        for item in request.record_items
    }
    for neighbor in response.neighbors:
        if neighbor["source_message_id"] not in focus_ids:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "response source is outside the sealed focus."
            )
        target = (neighbor["target_record_type_id"], neighbor["target_record_id"])
        if target not in records:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "response target is outside record_items."
            )
        if neighbor["target_revision"] != records[target]:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "response target_revision does not match the sealed record."
            )


def _validate_neighbors(value: Any) -> None:
    neighbors = _validate.sequence(value, "neighbors", MAX_SPATIAL_RECORD_V2_RESULTS)
    seen_targets: set[tuple[str, str]] = set()
    for expected_rank, neighbor in enumerate(neighbors, start=1):
        if not isinstance(neighbor, Mapping):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "neighbor must be an object."
            )
        _validate.exact_fields(neighbor, _NEIGHBOR_FIELDS, "neighbor")
        rank = neighbor["rank"]
        if type(rank) is not int or rank != expected_rank:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "neighbor ranks must be contiguous and match response order."
            )
        _validate.canonical_uuid(neighbor["source_message_id"], "source_message_id")
        target = (
            _record_type_id(neighbor["target_record_type_id"]),
            _record_id(neighbor["target_record_id"]),
        )
        if target in seen_targets:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "neighbor target is duplicated."
            )
        seen_targets.add(target)
        _revision(neighbor["target_revision"], "target_revision")
        _validate.score(neighbor["score_micros"])


def _validate_focus_items(value: Any) -> tuple[Mapping[str, Any], ...]:
    items = _validate.sequence(value, "focus_items", MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS)
    if not items:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "focus_items must be non-empty."
        )
    seen: set[str] = set()
    aggregate = 0
    result: list[Mapping[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "focus_items item must be an object."
            )
        _validate.exact_fields(item, _FOCUS_ITEM_FIELDS, "focus_items item")
        message_id = _validate.canonical_uuid(item["source_message_id"], "source_message_id")
        if message_id in seen:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "focus_items contains a duplicate source_message_id."
            )
        seen.add(message_id)
        text = _validate.bounded_text(
            item["text"], "focus item text", MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES
        )
        aggregate += len(text.encode("utf-8"))
        if aggregate > MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "focus_items exceeds its aggregate text bound."
            )
        result.append(item)
    return tuple(result)


def _validate_record_items(value: Any) -> None:
    items = _validate.sequence(value, "record_items", MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS)
    seen: set[tuple[str, str]] = set()
    aggregate = 0
    for item in items:
        if not isinstance(item, Mapping):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "record_items item must be an object."
            )
        _validate.exact_fields(item, _RECORD_ITEM_FIELDS, "record_items item")
        identity = (_record_type_id(item["record_type_id"]), _record_id(item["record_id"]))
        if identity in seen:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "record_items contains a duplicate record identity."
            )
        seen.add(identity)
        _revision(item["revision"], "revision")
        text = _validate.bounded_text(
            item["text"], "record item text", MAX_SPATIAL_RECORD_V2_TEXT_BYTES
        )
        aggregate += len(text.encode("utf-8"))
        if aggregate > MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES:
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "record_items exceeds its aggregate text bound."
            )


def _record_type_id(value: Any) -> str:
    try:
        return validate_domain_record_declaration_identity(value)
    except DomainRecordValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "record_type_id is invalid."
        ) from exc


def _record_id(value: Any) -> str:
    try:
        return validate_domain_record_uuid("record_id", value)
    except DomainRecordValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            "record_id is invalid."
        ) from exc


def _revision(value: Any, field_name: str) -> int:
    if type(value) is not int or not 1 <= value < (1 << 63):
        raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
            f"{field_name} is invalid."
        )
    return value


__all__ = tuple(
    name
    for name in globals()
    if name.startswith("SPATIAL_")
    or name.startswith("MAX_SPATIAL_")
    or name.startswith("SpatialSemanticRecordNeighborhoodRankV2")
    or name.startswith("spatial_semantic_record_neighborhood_focus_batch_digest")
    or name.startswith("validate_semantic_record_rank_v2_")
)
