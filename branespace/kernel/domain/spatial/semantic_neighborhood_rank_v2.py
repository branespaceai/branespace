from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME = "spatial.semantic_neighborhood.rank"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.spatial_semantics"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID = (
    "ai.branespace.spatial.local_lexical.neighborhood_v2"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID = "spatial.semantic_neighborhood.rank.v2"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID = (
    "spatial.semantic_neighborhood.rank.request.v2"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID = (
    "spatial.semantic_neighborhood.rank.response.v2"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION = 2
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL = (
    "spatial.semantic_neighborhood.focus_batch_digest.v2"
)

MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS = 16
MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES = 64 * 1024
MAX_SPATIAL_V2_CANDIDATE_ITEMS = 256
MAX_SPATIAL_V2_CANDIDATE_SESSIONS = 64
MAX_SPATIAL_V2_CANDIDATE_TEXT_BYTES = 512 * 1024
MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES = 32 * 1024
MAX_SPATIAL_V2_RESULTS = 256
MAX_SPATIAL_V2_PROVIDER_SNAPSHOT_ID_BYTES = 255
MAX_SPATIAL_V2_SNAPSHOT_GENERATION = (1 << 63) - 1

# Filled from the exact inert steward package in plugins/core.spatial_semantics.
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST = (
    "sha256:4e823db513a5b448a883277000811a49041b2f82337b0a25a91dd9ae062df269"
)

_OPERATIONS = frozenset(("open", "append_focus", "rank", "close"))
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
    | {"provider_snapshot_id", "snapshot_generation", "max_results", "candidate_items"},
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
_MESSAGE_ITEM_FIELDS = frozenset(("message_id", "session_id", "text"))
_NEIGHBOR_FIELDS = frozenset(
    (
        "rank",
        "source_message_id",
        "target_session_id",
        "target_message_id",
        "score_micros",
    )
)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


class SpatialSemanticNeighborhoodRankV2ContractValidationError(ValueError):
    """Raised when a whole-conversation message-rank payload is invalid."""


@dataclass(frozen=True)
class SpatialSemanticNeighborhoodRankV2Request:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_rank_v2_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticNeighborhoodRankV2Request:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]

    @property
    def focus_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("focus_items", ()))

    @property
    def candidate_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("candidate_items", ()))


@dataclass(frozen=True)
class SpatialSemanticNeighborhoodRankV2Response:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_rank_v2_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticNeighborhoodRankV2Response:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]

    @property
    def neighbors(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload.get("neighbors", ()))


def spatial_semantic_neighborhood_focus_batch_digest(
    *,
    snapshot_id: str,
    snapshot_generation: int,
    ordinal: int,
    focus_items: Any,
    final: bool,
) -> str:
    snapshot_id = _canonical_uuid(snapshot_id, "snapshot_id")
    generation = _generation(snapshot_generation, "snapshot_generation")
    ordinal = _positive_ordinal(ordinal)
    if ordinal != generation + 1:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "ordinal must be the next snapshot generation."
        )
    items = _validate_message_items(
        focus_items,
        field_name="focus_items",
        maximum_items=MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS,
        maximum_text_bytes=MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES,
        require_non_empty=True,
    )
    final = _boolean(final, "final")
    envelope = {
        "digest_protocol": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL,
        "snapshot_id": snapshot_id,
        "snapshot_generation": generation,
        "ordinal": ordinal,
        "focus_items": list(items),
        "final": final,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def validate_rank_v2_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "request payload")
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        field_name="request payload",
    )
    operation = _operation(value.get("operation"))
    _exact_fields(value, _REQUEST_FIELDS[operation], "request payload")
    _canonical_uuid(value["snapshot_id"], "snapshot_id")

    if operation == "open":
        _canonical_uuid(value["focus_session_id"], "focus_session_id")
    elif operation == "append_focus":
        _provider_snapshot_id(value["provider_snapshot_id"])
        expected_digest = spatial_semantic_neighborhood_focus_batch_digest(
            snapshot_id=value["snapshot_id"],
            snapshot_generation=value["snapshot_generation"],
            ordinal=value["ordinal"],
            focus_items=value["focus_items"],
            final=value["final"],
        )
        if value["batch_digest"] != expected_digest:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "batch_digest does not match the exact focus batch."
            )
    elif operation == "rank":
        _provider_snapshot_id(value["provider_snapshot_id"])
        if _generation(value["snapshot_generation"], "snapshot_generation") < 1:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank request requires an accumulated focus generation."
            )
        _max_results(value["max_results"])
        candidates = _validate_message_items(
            value["candidate_items"],
            field_name="candidate_items",
            maximum_items=MAX_SPATIAL_V2_CANDIDATE_ITEMS,
            maximum_text_bytes=MAX_SPATIAL_V2_CANDIDATE_TEXT_BYTES,
            require_non_empty=False,
        )
        if len({item["session_id"] for item in candidates}) > MAX_SPATIAL_V2_CANDIDATE_SESSIONS:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "candidate_items contain too many sessions."
            )
    else:
        _provider_snapshot_id(value["provider_snapshot_id"])
        _generation(value["snapshot_generation"], "snapshot_generation")
    return freeze_json_like(value)


def validate_rank_v2_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "response payload")
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        field_name="response payload",
    )
    operation = _operation(value.get("operation"))
    _exact_fields(value, _RESPONSE_FIELDS[operation], "response payload")
    _canonical_uuid(value["snapshot_id"], "snapshot_id")
    _provider_snapshot_id(value["provider_snapshot_id"])
    generation = _generation(value["snapshot_generation"], "snapshot_generation")

    if operation == "open":
        if generation != 0:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "open response snapshot_generation must be zero."
            )
    elif operation == "append_focus":
        ordinal = _positive_ordinal(value["ordinal"])
        if generation != ordinal:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "append_focus response generation must equal ordinal."
            )
        _sha256(value["batch_digest"], "batch_digest")
        _boolean(value["final"], "final")
    elif operation == "rank":
        if generation < 1:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response requires an accumulated focus generation."
            )
        if _boolean(value["complete"], "complete") is not True:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response must declare the bounded result complete."
            )
        _validate_neighbors(value["neighbors"])
    elif _boolean(value["closed"], "closed") is not True:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "close response must acknowledge closed state."
        )
    return freeze_json_like(value)


def validate_rank_v2_response_for_request(
    request: SpatialSemanticNeighborhoodRankV2Request,
    response: SpatialSemanticNeighborhoodRankV2Response,
    *,
    focus_message_ids: Iterable[str] | None = None,
) -> None:
    if response.operation != request.operation:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "response operation does not match request."
        )
    if response.payload["snapshot_id"] != request.payload["snapshot_id"]:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "response snapshot_id does not match request."
        )
    operation = request.operation
    if operation == "open":
        return
    if response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "response provider_snapshot_id does not match request."
        )
    if operation == "append_focus":
        if (
            response.payload["snapshot_generation"] != request.payload["ordinal"]
            or response.payload["ordinal"] != request.payload["ordinal"]
            or response.payload["batch_digest"] != request.payload["batch_digest"]
            or response.payload["final"] is not request.payload["final"]
        ):
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "append_focus response does not acknowledge the exact batch."
            )
        return
    if response.payload["snapshot_generation"] != request.payload["snapshot_generation"]:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "response snapshot_generation does not match request."
        )
    if operation == "close":
        return
    if len(response.neighbors) > request.payload["max_results"]:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "response exceeds the requested result bound."
        )
    if focus_message_ids is None:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "rank response validation requires the sealed focus identities."
        )
    focus_ids = {_canonical_uuid(value, "focus_message_id") for value in focus_message_ids}
    candidates = {item["message_id"]: item["session_id"] for item in request.candidate_items}
    for neighbor in response.neighbors:
        if neighbor["source_message_id"] not in focus_ids:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "response source is outside the sealed focus."
            )
        target_id = neighbor["target_message_id"]
        if target_id not in candidates:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "response target is outside candidate_items."
            )
        if neighbor["target_session_id"] != candidates[target_id]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "response target_session_id does not match the sealed candidate."
            )


def _validate_neighbors(value: Any) -> None:
    neighbors = _sequence(value, "neighbors", MAX_SPATIAL_V2_RESULTS)
    seen_targets: set[tuple[str, str]] = set()
    for expected_rank, neighbor in enumerate(neighbors, start=1):
        if not isinstance(neighbor, Mapping):
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "neighbor must be an object."
            )
        _exact_fields(neighbor, _NEIGHBOR_FIELDS, "neighbor")
        rank = neighbor["rank"]
        if type(rank) is not int or rank != expected_rank:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "neighbor ranks must be contiguous and match response order."
            )
        source_id = _canonical_uuid(neighbor["source_message_id"], "source_message_id")
        target_session_id = _canonical_uuid(neighbor["target_session_id"], "target_session_id")
        target_id = _canonical_uuid(neighbor["target_message_id"], "target_message_id")
        target = (target_session_id, target_id)
        if source_id == target_id or target in seen_targets:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "neighbor target is duplicated or self-referential."
            )
        seen_targets.add(target)
        _score(neighbor["score_micros"])


def _validate_message_items(
    value: Any,
    *,
    field_name: str,
    maximum_items: int,
    maximum_text_bytes: int,
    require_non_empty: bool,
) -> tuple[Mapping[str, Any], ...]:
    items = _sequence(value, field_name, maximum_items)
    if require_non_empty and not items:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} must be non-empty."
        )
    seen: set[str] = set()
    aggregate = 0
    result: list[Mapping[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                f"{field_name} item must be an object."
            )
        _exact_fields(item, _MESSAGE_ITEM_FIELDS, f"{field_name} item")
        message_id = _canonical_uuid(item["message_id"], "message_id")
        if message_id in seen:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                f"{field_name} contains a duplicate message_id."
            )
        seen.add(message_id)
        _canonical_uuid(item["session_id"], "session_id")
        text = _bounded_text(item["text"], "item text", MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES)
        aggregate += len(text.encode("utf-8"))
        if aggregate > maximum_text_bytes:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                f"{field_name} exceeds its aggregate text bound."
            )
        result.append(item)
    return tuple(result)


def _schema(value: Mapping[str, Any], *, schema_id: str, field_name: str) -> None:
    if value.get("schema_id") != schema_id:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} schema_id is unsupported."
        )
    if value.get("schema_version") != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _operation(value: Any) -> str:
    if type(value) is not str or value not in _OPERATIONS:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError("operation is invalid.")
    return value


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} must be an object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} must be an object."
        )
    return compatible


def _exact_fields(
    value: Mapping[str, Any], expected: frozenset[str] | set[str], field: str
) -> None:
    if set(value) != set(expected):
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field} fields are invalid."
        )


def _sequence(value: Any, field_name: str, maximum: int) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} must be an array."
        )
    if len(value) > maximum:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} exceeds its item bound."
        )
    return value


def _canonical_uuid(value: Any, field_name: str) -> str:
    if type(value) is not str or value != value.strip():
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} is invalid."
        ) from exc
    if str(parsed) != value:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    return value


def _provider_snapshot_id(value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "provider_snapshot_id is invalid."
        )
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "provider_snapshot_id is invalid."
        ) from exc
    if b"\x00" in encoded or len(encoded) > MAX_SPATIAL_V2_PROVIDER_SNAPSHOT_ID_BYTES:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "provider_snapshot_id is invalid."
        )
    return value


def _generation(value: Any, field_name: str) -> int:
    if type(value) is not int or not 0 <= value <= MAX_SPATIAL_V2_SNAPSHOT_GENERATION:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    return value


def _positive_ordinal(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_SPATIAL_V2_SNAPSHOT_GENERATION:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError("ordinal is invalid.")
    return value


def _max_results(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_SPATIAL_V2_RESULTS:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "max_results is outside the closed bound."
        )
    return value


def _boolean(value: Any, field_name: str) -> bool:
    if type(value) is not bool:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    return value


def _sha256(value: Any, field_name: str) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    return value


def _score(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= 1_000_000:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            "score_micros is outside [0, 1000000]."
        )
    return value


def _bounded_text(value: Any, field_name: str, maximum_bytes: int) -> str:
    if type(value) is not str or not value:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
            f"{field_name} is invalid."
        ) from exc
    if b"\x00" in encoded or len(encoded) > maximum_bytes:
        raise SpatialSemanticNeighborhoodRankV2ContractValidationError(f"{field_name} is invalid.")
    return value


__all__ = tuple(
    name
    for name in globals()
    if name.startswith("SPATIAL_")
    or name.startswith("MAX_SPATIAL_")
    or name.startswith("SpatialSemanticNeighborhoodRankV2")
    or name.startswith("spatial_semantic_neighborhood_focus_batch_digest")
    or name.startswith("validate_rank_v2_")
)
