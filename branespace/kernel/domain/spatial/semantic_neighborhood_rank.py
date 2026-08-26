from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME = "spatial.semantic_neighborhood.rank"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.spatial_semantics"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID = (
    "ai.branespace.spatial.local_lexical.default"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID = "spatial.semantic_neighborhood.rank.v1"
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID = (
    "spatial.semantic_neighborhood.rank.request.v1"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID = (
    "spatial.semantic_neighborhood.rank.response.v1"
)
SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION = 1

MAX_SPATIAL_FOCUS_TURNS = 8
MAX_SPATIAL_FOCUS_ITEMS = 16
MAX_SPATIAL_FOCUS_TEXT_BYTES = 64 * 1024
MAX_SPATIAL_CANDIDATE_SESSIONS = 64
MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION = 4
MAX_SPATIAL_CANDIDATE_TURNS = 128
MAX_SPATIAL_CANDIDATE_ITEMS = 256
MAX_SPATIAL_CANDIDATE_TEXT_BYTES = 512 * 1024
MAX_SPATIAL_CONTENT_OBJECT_BYTES = 32 * 1024
MAX_SPATIAL_NEIGHBORS = 24
DEFAULT_SPATIAL_NEIGHBORS = 12
MAX_SPATIAL_PREVIEW_CHARACTERS = 280

SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST = (
    "sha256:6c19f983f53e37e8e3eccd887934496244e28afc905fded1b413d2e56a5f4056"
)

_REQUEST_REQUIRED_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "focus_session_id",
        "max_neighbors",
        "focus_items",
        "candidate_items",
    )
)
_REQUEST_OPTIONAL_FIELDS = frozenset(("focus_turn_id",))
_ITEM_FIELDS = frozenset(("message_id", "session_id", "text"))
_RESPONSE_FIELDS = frozenset(("schema_id", "schema_version", "neighbors"))
_NEIGHBOR_FIELDS = frozenset(
    ("source_message_id", "target_session_id", "target_message_id", "score_micros")
)


class SpatialSemanticNeighborhoodContractValidationError(ValueError):
    """Raised when a rank-provider payload violates the closed v1 contract."""


@dataclass(frozen=True)
class SpatialSemanticNeighborhoodRankRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_rank_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticNeighborhoodRankRequest:
        return cls(payload)

    @property
    def focus_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["focus_items"])

    @property
    def candidate_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["candidate_items"])


@dataclass(frozen=True)
class SpatialSemanticNeighborhoodRankResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_rank_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticNeighborhoodRankResponse:
        return cls(payload)

    @property
    def neighbors(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["neighbors"])


def validate_rank_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "request payload")
    _required_and_optional_fields(
        value,
        required=_REQUEST_REQUIRED_FIELDS,
        optional=_REQUEST_OPTIONAL_FIELDS,
        field_name="request payload",
    )
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        field_name="request payload",
    )
    focus_session_id = _canonical_uuid(value["focus_session_id"], "focus_session_id")
    if "focus_turn_id" in value:
        _canonical_uuid(value["focus_turn_id"], "focus_turn_id")
    max_neighbors = value["max_neighbors"]
    if type(max_neighbors) is not int or not 1 <= max_neighbors <= MAX_SPATIAL_NEIGHBORS:
        raise SpatialSemanticNeighborhoodContractValidationError(
            "max_neighbors is outside the closed bound."
        )
    focus = _validate_items(
        value["focus_items"],
        field_name="focus_items",
        maximum_items=MAX_SPATIAL_FOCUS_ITEMS,
        maximum_text_bytes=MAX_SPATIAL_FOCUS_TEXT_BYTES,
        require_non_empty=True,
    )
    candidates = _validate_items(
        value["candidate_items"],
        field_name="candidate_items",
        maximum_items=MAX_SPATIAL_CANDIDATE_ITEMS,
        maximum_text_bytes=MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
        require_non_empty=False,
    )
    if any(item["session_id"] != focus_session_id for item in focus):
        raise SpatialSemanticNeighborhoodContractValidationError(
            "focus_items must belong to focus_session_id."
        )
    if any(item["session_id"] == focus_session_id for item in candidates):
        raise SpatialSemanticNeighborhoodContractValidationError(
            "candidate_items must be cross-session."
        )
    if len({item["session_id"] for item in candidates}) > MAX_SPATIAL_CANDIDATE_SESSIONS:
        raise SpatialSemanticNeighborhoodContractValidationError(
            "candidate_items contain too many sessions."
        )
    return freeze_json_like(value)


def validate_rank_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "response payload")
    _exact_fields(value, _RESPONSE_FIELDS, "response payload")
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        field_name="response payload",
    )
    neighbors = value["neighbors"]
    if not isinstance(neighbors, Sequence) or isinstance(neighbors, str | bytes | bytearray):
        raise SpatialSemanticNeighborhoodContractValidationError(
            "response neighbors must be an array."
        )
    if len(neighbors) > MAX_SPATIAL_NEIGHBORS:
        raise SpatialSemanticNeighborhoodContractValidationError(
            "response contains too many neighbors."
        )
    seen: set[tuple[str, str, str]] = set()
    for neighbor in neighbors:
        if not isinstance(neighbor, Mapping):
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response neighbor must be an object."
            )
        _exact_fields(neighbor, _NEIGHBOR_FIELDS, "response neighbor")
        source_id = _canonical_uuid(neighbor["source_message_id"], "source_message_id")
        target_session_id = _canonical_uuid(neighbor["target_session_id"], "target_session_id")
        target_id = _canonical_uuid(neighbor["target_message_id"], "target_message_id")
        identity = (source_id, target_session_id, target_id)
        if source_id == target_id or identity in seen:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response neighbor identity is duplicated or self-referential."
            )
        seen.add(identity)
        score_micros = neighbor["score_micros"]
        if type(score_micros) is not int:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response neighbor score_micros is invalid."
            )
        if not 0 <= score_micros <= 1_000_000:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response neighbor score_micros is outside [0, 1000000]."
            )
    return freeze_json_like(value)


def validate_rank_response_for_request(
    request: SpatialSemanticNeighborhoodRankRequest,
    response: SpatialSemanticNeighborhoodRankResponse,
) -> None:
    focus_ids = {item["message_id"] for item in request.focus_items}
    candidate_sessions_by_id = {
        item["message_id"]: item["session_id"] for item in request.candidate_items
    }
    if len(response.neighbors) > request.payload["max_neighbors"]:
        raise SpatialSemanticNeighborhoodContractValidationError(
            "response exceeds the requested neighbor bound."
        )
    for neighbor in response.neighbors:
        if neighbor["source_message_id"] not in focus_ids:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response source is outside focus_items."
            )
        target_message_id = neighbor["target_message_id"]
        if target_message_id not in candidate_sessions_by_id:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response target is outside candidate_items."
            )
        if neighbor["target_session_id"] != candidate_sessions_by_id[target_message_id]:
            raise SpatialSemanticNeighborhoodContractValidationError(
                "response target_session_id does not match the sealed target message."
            )


def _validate_items(
    value: Any,
    *,
    field_name: str,
    maximum_items: int,
    maximum_text_bytes: int,
    require_non_empty: bool,
) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} must be an array.")
    if require_non_empty and not value:
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} must be non-empty.")
    if len(value) > maximum_items:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} exceeds its item bound."
        )
    aggregate = 0
    message_ids: set[str] = set()
    result: list[Mapping[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise SpatialSemanticNeighborhoodContractValidationError(
                f"{field_name} item must be an object."
            )
        _exact_fields(item, _ITEM_FIELDS, f"{field_name} item")
        message_id = _canonical_uuid(item["message_id"], "message_id")
        if message_id in message_ids:
            raise SpatialSemanticNeighborhoodContractValidationError(
                f"{field_name} contains a duplicate message_id."
            )
        message_ids.add(message_id)
        _canonical_uuid(item["session_id"], "session_id")
        text = _bounded_text(item["text"], "item text", MAX_SPATIAL_CONTENT_OBJECT_BYTES)
        aggregate += len(text.encode("utf-8"))
        if aggregate > maximum_text_bytes:
            raise SpatialSemanticNeighborhoodContractValidationError(
                f"{field_name} exceeds its aggregate text bound."
            )
        result.append(item)
    return tuple(result)


def _schema(value: Mapping[str, Any], *, schema_id: str, field_name: str) -> None:
    if value["schema_id"] != schema_id:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} schema_id is unsupported."
        )
    if value["schema_version"] != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} must be an object.")
    return compatible


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], field_name: str) -> None:
    if set(value) != expected:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} fields are invalid."
        )


def _required_and_optional_fields(
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str],
    field_name: str,
) -> None:
    fields = set(value)
    if not required.issubset(fields) or not fields.issubset(required | optional):
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} fields are invalid."
        )


def _canonical_uuid(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} is invalid.")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SpatialSemanticNeighborhoodContractValidationError(
            f"{field_name} is invalid."
        ) from exc
    if str(parsed) != value:
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} is invalid.")
    return value


def _bounded_text(value: Any, field_name: str, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > maximum_bytes
    ):
        raise SpatialSemanticNeighborhoodContractValidationError(f"{field_name} is invalid.")
    return value


__all__ = tuple(
    name
    for name in globals()
    if name.startswith("SPATIAL_")
    or name.startswith("MAX_SPATIAL_")
    or name.startswith("DEFAULT_SPATIAL_")
    or name.startswith("SpatialSemantic")
    or name.startswith("validate_rank_")
)
