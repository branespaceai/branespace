from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

RELEVANCE_HOST_PROJECTION_JOB_TYPE = "relevance.projection.host_local.v1"
RELEVANCE_HOST_PROJECTION_JOB_METADATA_SCHEMA_ID = "relevance.projection.host_local.job_metadata.v1"
RELEVANCE_HOST_PROJECTION_JOB_AUTHORIZATION_SCHEMA_ID = (
    "relevance.projection.host_local.job_authorization.v1"
)
RELEVANCE_HOST_PROJECTION_GENERATION_SCHEMA_ID = "relevance.projection.host_local.generation.v1"
RELEVANCE_HOST_PROJECTION_BASE_GENERATION_SCHEMA_ID = (
    "relevance.projection.host_local.base_generation.v1"
)
RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID = (
    "relevance.projection.host_local.ranking_descriptor.v1"
)
RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID = "relevance.projection.host_local.operation.v1"
RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID = "relevance.projection.host_local.facet_set.v1"
RELEVANCE_HOST_PROJECTION_MAINTENANCE_AUTHORITY_SCOPE_SCHEMA_ID = (
    "relevance.projection.host_local.maintenance_authority_scope.v1"
)
RELEVANCE_HOST_PROJECTION_MAINTENANCE_ROUTE_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection_maintenance_route_digest.v1"
)
RELEVANCE_HOST_PROJECTION_CHECKPOINT_SCHEMA_ID = "relevance.projection.host_local.checkpoint.v1"
RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION = 1
MAX_RELEVANCE_HOST_PROJECTION_REVISION = 9_007_199_254_740_991
MAX_RELEVANCE_HOST_PROJECTION_DIMENSIONS = 8_192
MAX_RELEVANCE_HOST_PROJECTION_FACETS = 64

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_AUTHORITY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)


class RelevanceHostProjectionValidationError(ValueError):
    """Raised when host-local relevance projection coordination is malformed."""


class RelevanceHostProjectionLifecycleState(StrEnum):
    ACTIVE = "active"
    PROMOTION_RESERVED = "promotion_reserved"
    PROMOTED = "promoted"
    INVALIDATED = "invalidated"
    OUTCOME_UNKNOWN = "outcome_unknown"


class RelevanceHostProjectionReadinessState(StrEnum):
    INDEXING = "indexing"
    DEGRADED = "degraded"
    READY = "ready"
    UNAVAILABLE = "unavailable"


class RelevanceHostProjectionCoverageState(StrEnum):
    LAGGING = "lagging"
    PARTIAL = "partial"
    COMPLETE = "complete"


class RelevanceHostProjectionOperationKind(StrEnum):
    SEED = "seed"
    APPLY = "apply"
    FINALIZE = "finalize"


class RelevanceHostProjectionSpaceKind(StrEnum):
    VECTOR = "vector"
    PROVIDER_PRIVATE = "provider_private"


def validate_relevance_host_projection_lifecycle_state(
    value: RelevanceHostProjectionLifecycleState | str,
) -> RelevanceHostProjectionLifecycleState:
    return _enum(value, RelevanceHostProjectionLifecycleState, "lifecycle state")


def validate_relevance_host_projection_readiness_state(
    value: RelevanceHostProjectionReadinessState | str,
) -> RelevanceHostProjectionReadinessState:
    return _enum(value, RelevanceHostProjectionReadinessState, "readiness state")


def validate_relevance_host_projection_coverage_state(
    value: RelevanceHostProjectionCoverageState | str,
) -> RelevanceHostProjectionCoverageState:
    return _enum(value, RelevanceHostProjectionCoverageState, "coverage state")


def validate_relevance_host_projection_operation_kind(
    value: RelevanceHostProjectionOperationKind | str,
) -> RelevanceHostProjectionOperationKind:
    return _enum(value, RelevanceHostProjectionOperationKind, "operation kind")


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RelevanceHostProjectionValidationError(f"{field_name} must be an object.")
    return dict(value)


def _exact_fields(value: Mapping[str, Any], fields: frozenset[str], field_name: str) -> None:
    if frozenset(value) != fields:
        raise RelevanceHostProjectionValidationError(f"{field_name} fields are not exact.")


def _schema(value: Mapping[str, Any], schema_id: str, field_name: str) -> None:
    _fixed("schema_id", value["schema_id"], schema_id)
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION
    ):
        raise RelevanceHostProjectionValidationError(f"{field_name} schema version is invalid.")


def _fixed(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")


def _digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _authority(field_name: str, value: Any) -> str:
    if type(value) is not str or _AUTHORITY_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _text(field_name: str, value: Any, *, maximum: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    encoded = value.encode("utf-8", errors="strict")
    if b"\x00" in encoded or len(encoded) > maximum:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.") from exc
    if parsed.variant != uuid.RFC_4122 or str(parsed) != value:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _positive_revision(field_name: str, value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_RELEVANCE_HOST_PROJECTION_REVISION:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _nonnegative_revision(field_name: str, value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_RELEVANCE_HOST_PROJECTION_REVISION:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return value


def _timestamp(field_name: str, value: Any) -> str:
    return _text(field_name, value, maximum=64)


def _enum[EnumT: StrEnum](value: EnumT | str, enum_type: type[EnumT], label: str) -> EnumT:
    if type(value) is enum_type:
        return value
    if type(value) is str:
        try:
            return enum_type(value)
        except ValueError as exc:
            raise RelevanceHostProjectionValidationError(f"{label} is unsupported.") from exc
    raise RelevanceHostProjectionValidationError(f"{label} must be a string.")
