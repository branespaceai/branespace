from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
    validate_domain_record_declaration_identity,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME = (
    "spatial.semantic_record_neighborhood.rank"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.spatial_semantics"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID = (
    "ai.branespace.spatial.local_lexical.semantic_record"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID = (
    "spatial.semantic_record_neighborhood.rank.v1"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.request.v1"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.response.v1"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_SCHEMA_VERSION = 1

MAX_SPATIAL_RECORD_FOCUS_ITEMS = 16
MAX_SPATIAL_RECORD_FOCUS_TEXT_BYTES = 64 * 1024
MAX_SPATIAL_RECORD_CANDIDATE_ITEMS = 256
MAX_SPATIAL_RECORD_CANDIDATE_TEXT_BYTES = 512 * 1024
MAX_SPATIAL_RECORD_TEXT_BYTES = 2 * 1024
MAX_SPATIAL_RECORD_NEIGHBORS = 24
DEFAULT_SPATIAL_RECORD_NEIGHBORS = 12

# Filled from the exact inert steward package in plugins/core.spatial_semantics.
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST = (
    "sha256:6e49fc0ef6f48dc2cefd28743c608392a83eb635366ffbcd9846519f169e3dee"
)

_REQUEST_REQUIRED_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "focus_session_id",
        "max_neighbors",
        "focus_items",
        "record_items",
    )
)
_REQUEST_OPTIONAL_FIELDS = frozenset(("focus_turn_id",))
_FOCUS_ITEM_FIELDS = frozenset(("source_message_id", "text"))
_RECORD_ITEM_FIELDS = frozenset(("record_type_id", "record_id", "revision", "text"))
_RESPONSE_FIELDS = frozenset(("schema_id", "schema_version", "neighbors"))
_NEIGHBOR_FIELDS = frozenset(
    (
        "source_message_id",
        "target_record_type_id",
        "target_record_id",
        "target_revision",
        "score_micros",
    )
)


class SpatialSemanticRecordNeighborhoodContractValidationError(ValueError):
    """Raised when a semantic-record rank payload violates the closed contract."""


@dataclass(frozen=True)
class SpatialSemanticRecordNeighborhoodRankRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_semantic_record_rank_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticRecordNeighborhoodRankRequest:
        return cls(payload)

    @property
    def focus_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["focus_items"])

    @property
    def record_items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["record_items"])


@dataclass(frozen=True)
class SpatialSemanticRecordNeighborhoodRankResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_semantic_record_rank_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SpatialSemanticRecordNeighborhoodRankResponse:
        return cls(payload)

    @property
    def neighbors(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["neighbors"])


def validate_semantic_record_rank_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "request payload")
    _required_and_optional_fields(
        value,
        required=_REQUEST_REQUIRED_FIELDS,
        optional=_REQUEST_OPTIONAL_FIELDS,
        field_name="request payload",
    )
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        field_name="request payload",
    )
    _canonical_uuid(value["focus_session_id"], "focus_session_id")
    if "focus_turn_id" in value:
        _canonical_uuid(value["focus_turn_id"], "focus_turn_id")
    max_neighbors = value["max_neighbors"]
    if type(max_neighbors) is not int or not 1 <= max_neighbors <= MAX_SPATIAL_RECORD_NEIGHBORS:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "max_neighbors is outside the closed bound."
        )
    _validate_focus_items(value["focus_items"])
    _validate_record_items(value["record_items"])
    return freeze_json_like(value)


def validate_semantic_record_rank_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "response payload")
    _exact_fields(value, _RESPONSE_FIELDS, "response payload")
    _schema(
        value,
        schema_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        field_name="response payload",
    )
    neighbors = value["neighbors"]
    if not isinstance(neighbors, Sequence) or isinstance(neighbors, str | bytes | bytearray):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "response neighbors must be an array."
        )
    if len(neighbors) > MAX_SPATIAL_RECORD_NEIGHBORS:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "response contains too many neighbors."
        )
    seen: set[tuple[str, str, str, int]] = set()
    for neighbor in neighbors:
        if not isinstance(neighbor, Mapping):
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response neighbor must be an object."
            )
        _exact_fields(neighbor, _NEIGHBOR_FIELDS, "response neighbor")
        source_message_id = _canonical_uuid(neighbor["source_message_id"], "source_message_id")
        target_record_type_id = _record_type_id(neighbor["target_record_type_id"])
        target_record_id = _record_id(neighbor["target_record_id"])
        target_revision = _revision(neighbor["target_revision"], "target_revision")
        identity = (
            source_message_id,
            target_record_type_id,
            target_record_id,
            target_revision,
        )
        if identity in seen:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response neighbor identity is duplicated."
            )
        seen.add(identity)
        score_micros = neighbor["score_micros"]
        if type(score_micros) is not int or not 0 <= score_micros <= 1_000_000:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response neighbor score_micros is outside [0, 1000000]."
            )
    return freeze_json_like(value)


def validate_semantic_record_rank_response_for_request(
    request: SpatialSemanticRecordNeighborhoodRankRequest,
    response: SpatialSemanticRecordNeighborhoodRankResponse,
) -> None:
    focus_ids = {item["source_message_id"] for item in request.focus_items}
    record_revisions = {
        (item["record_type_id"], item["record_id"]): item["revision"]
        for item in request.record_items
    }
    if len(response.neighbors) > request.payload["max_neighbors"]:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "response exceeds the requested neighbor bound."
        )
    for neighbor in response.neighbors:
        if neighbor["source_message_id"] not in focus_ids:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response source is outside focus_items."
            )
        target = (neighbor["target_record_type_id"], neighbor["target_record_id"])
        if target not in record_revisions:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response target is outside record_items."
            )
        if neighbor["target_revision"] != record_revisions[target]:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "response target_revision does not match the sealed record."
            )


def _validate_focus_items(value: Any) -> None:
    items = _sequence(value, "focus_items", MAX_SPATIAL_RECORD_FOCUS_ITEMS)
    if not items:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "focus_items must be non-empty."
        )
    seen: set[str] = set()
    aggregate = 0
    for item in items:
        if not isinstance(item, Mapping):
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "focus_items item must be an object."
            )
        _exact_fields(item, _FOCUS_ITEM_FIELDS, "focus_items item")
        message_id = _canonical_uuid(item["source_message_id"], "source_message_id")
        if message_id in seen:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "focus_items contains a duplicate source_message_id."
            )
        seen.add(message_id)
        text = _bounded_text(item["text"], "focus item text", 32 * 1024)
        aggregate += len(text.encode("utf-8"))
        if aggregate > MAX_SPATIAL_RECORD_FOCUS_TEXT_BYTES:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "focus_items exceeds its aggregate text bound."
            )


def _validate_record_items(value: Any) -> None:
    items = _sequence(value, "record_items", MAX_SPATIAL_RECORD_CANDIDATE_ITEMS)
    seen: set[tuple[str, str]] = set()
    aggregate = 0
    for item in items:
        if not isinstance(item, Mapping):
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "record_items item must be an object."
            )
        _exact_fields(item, _RECORD_ITEM_FIELDS, "record_items item")
        identity = (_record_type_id(item["record_type_id"]), _record_id(item["record_id"]))
        if identity in seen:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "record_items contains a duplicate record identity."
            )
        seen.add(identity)
        _revision(item["revision"], "revision")
        text = _bounded_text(
            item["text"],
            "record item text",
            MAX_SPATIAL_RECORD_TEXT_BYTES,
        )
        aggregate += len(text.encode("utf-8"))
        if aggregate > MAX_SPATIAL_RECORD_CANDIDATE_TEXT_BYTES:
            raise SpatialSemanticRecordNeighborhoodContractValidationError(
                "record_items exceeds its aggregate text bound."
            )


def _sequence(value: Any, field_name: str, maximum_items: int) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} must be an array."
        )
    if len(value) > maximum_items:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} exceeds its item bound."
        )
    return value


def _schema(value: Mapping[str, Any], *, schema_id: str, field_name: str) -> None:
    if value["schema_id"] != schema_id:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} schema_id is unsupported."
        )
    if value["schema_version"] != SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_SCHEMA_VERSION:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} must be an object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} must be an object."
        )
    return compatible


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], field_name: str) -> None:
    if set(value) != expected:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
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
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} fields are invalid."
        )


def _canonical_uuid(value: Any, field_name: str) -> str:
    if type(value) is not str or value != value.strip():
        raise SpatialSemanticRecordNeighborhoodContractValidationError(f"{field_name} is invalid.")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} is invalid."
        ) from exc
    if str(parsed) != value:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(f"{field_name} is invalid.")
    return value


def _record_type_id(value: Any) -> str:
    try:
        return validate_domain_record_declaration_identity(value)
    except DomainRecordValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "record_type_id is invalid."
        ) from exc


def _record_id(value: Any) -> str:
    try:
        return validate_domain_record_uuid("record_id", value)
    except DomainRecordValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            "record_id is invalid."
        ) from exc


def _revision(value: Any, field_name: str) -> int:
    if type(value) is not int or not 1 <= value < (1 << 63):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(f"{field_name} is invalid.")
    return value


def _bounded_text(value: Any, field_name: str, maximum_bytes: int) -> str:
    if type(value) is not str or not value:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise SpatialSemanticRecordNeighborhoodContractValidationError(
            f"{field_name} is invalid."
        ) from exc
    if (
        any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(encoded) > maximum_bytes
    ):
        raise SpatialSemanticRecordNeighborhoodContractValidationError(f"{field_name} is invalid.")
    return value


__all__ = tuple(
    name
    for name in globals()
    if name.startswith("SPATIAL_")
    or name.startswith("MAX_SPATIAL_")
    or name.startswith("DEFAULT_SPATIAL_")
    or name.startswith("SpatialSemanticRecord")
    or name.startswith("validate_semantic_record_rank_")
)
