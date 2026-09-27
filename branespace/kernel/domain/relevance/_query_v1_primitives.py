from __future__ import annotations

import base64
import binascii
import math
import re
import struct
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

RELEVANCE_QUERY_CAPABILITY_NAME = "relevance.query"
RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.relevance"
RELEVANCE_QUERY_CONTRACT_ID = "relevance.query.v1"
RELEVANCE_QUERY_REQUEST_SCHEMA_ID = "relevance.query.request.v1"
RELEVANCE_QUERY_RESPONSE_SCHEMA_ID = "relevance.query.response.v1"
RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID = "relevance.query.authority_scope.v1"
RELEVANCE_FEDERATION_PROJECTION_SCHEMA_ID = "relevance.federation.v1"
RELEVANCE_QUERY_SCHEMA_VERSION = 1
RELEVANCE_QUERY_ROUTE_DIGEST_PROTOCOL = "relevance.query.route_digest.v1"
RELEVANCE_QUERY_REQUEST_DIGEST_PROTOCOL = "relevance.query.request_digest.v1"
RELEVANCE_QUERY_REQUIRED_RISK_CLASS = RiskClass.HIGH

# Filled from the exact inert steward package in plugins/core.relevance.
RELEVANCE_QUERY_CONTRACT_DIGEST = (
    "sha256:5d33a2c6edb14239c1c714bb8f8f69e5f4d925a419b1482236c314f622364323"
)

MAX_RELEVANCE_QUERY_TEXT_ITEMS = 16
MAX_RELEVANCE_QUERY_TEXT_CHARACTERS = 32_768
MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES = 65_536
MAX_RELEVANCE_QUERY_VECTOR_DIMENSIONS = 8_192
MAX_RELEVANCE_QUERY_VECTOR_DATA_CHARACTERS = 43_692
MAX_RELEVANCE_QUERY_TARGET_CLASSES = 64
MAX_RELEVANCE_QUERY_RESULTS = 256
MAX_RELEVANCE_QUERY_LINEAGE_ITEMS = 8
MAX_RELEVANCE_QUERY_SCORE_CHARACTERS = 64
MAX_RELEVANCE_QUERY_REQUEST_BYTES = 1_048_576
MAX_RELEVANCE_QUERY_RESPONSE_BYTES = 4_194_304
MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER = 9_007_199_254_740_991

RELEVANCE_QUERY_REQUEST_MODES = frozenset({"host_vector", "authority_query"})
RELEVANCE_QUERY_AUTHORITY_KINDS = frozenset(
    {"core_local", "plugin_local_provider", "external_provider"}
)
RELEVANCE_QUERY_DISCLOSURE_CLASSES = frozenset({"query_vector", "query_content"})
RELEVANCE_QUERY_EGRESS_CLASSES = frozenset(
    {
        "local_process",
        "local_network",
        "user_owned_remote",
        "external_provider",
    }
)
RELEVANCE_QUERY_ROUTE_KINDS = frozenset({"host_local_projection", "authority_local_provider"})
RELEVANCE_QUERY_PROVIDER_STATES = frozenset({"indexing", "ready", "degraded", "unavailable"})
RELEVANCE_QUERY_COVERAGE_STATES = frozenset({"complete", "partial", "lagging"})
RELEVANCE_QUERY_FRESHNESS_STATES = frozenset({"current", "stale", "indeterminate"})

_REQUEST_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_seal",
        "caller",
        "authority_scope",
        "focus",
        "query",
        "target_classes",
        "max_results",
        "route",
        "deadline_unix_ms",
    }
)
_REQUEST_BODY_FIELDS = _REQUEST_FIELDS - {"operation_seal"}
_CALLER_FIELDS = frozenset({"plugin_id", "purpose_id"})
_OPERATION_SEAL_FIELDS = frozenset(
    {
        "schema_version",
        "operation_nonce",
        "operation_id",
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "deadline_unix_ms",
        "request_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "route_digest",
    }
)
_AUTHORITY_SCOPE_FIELDS = frozenset(
    {
        "schema_version",
        "caller",
        "authority",
        "source",
        "settings",
        "connection",
        "provider",
        "contract",
        "corpus_id",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "route_kind",
        "query_mode",
        "disclosure",
        "destination",
    }
)
_AUTHORITY_SCOPE_AUTHORITY_FIELDS = frozenset({"kind", "mode_id", "authority_id", "binding_digest"})
_AUTHORITY_SCOPE_SOURCE_FIELDS = frozenset(
    {"plugin_id", "plugin_version", "manifest_digest", "runtime"}
)
_AUTHORITY_SCOPE_PROVIDER_FIELDS = frozenset(
    {
        "provider_id",
        "plugin_id",
        "provider_class",
        "plugin_version",
        "manifest_digest",
        "runtime_artifact_digest",
    }
)
_AUTHORITY_SCOPE_CONTRACT_FIELDS = frozenset({"contract_id", "contract_digest"})
_DISCLOSURE_FIELDS = {
    "query_vector": frozenset({"class", "vector_space_digest"}),
    "query_content": frozenset({"class", "modality", "material_class"}),
}
_DESTINATION_FIELDS = frozenset({"destination_id", "egress_class"})
_FOCUS_FIELDS = frozenset(
    {
        "authority_id",
        "conversation_brane_id",
        "conversation_version_brane_id",
        "completed_content_revision",
        "completed_content_digest",
    }
)
_AUTHORITY_QUERY_FIELDS = frozenset({"mode", "modality", "material_class", "items"})
_HOST_VECTOR_FIELDS = frozenset(
    {"mode", "modality", "vector_space_digest", "dimensions", "encoding", "data"}
)
_QUERY_ITEM_FIELDS = frozenset({"content_brane_id", "content_version_brane_id", "text"})
_TARGET_CLASS_FIELDS = frozenset(
    {
        "source_plugin_id",
        "brane_type_id",
        "version_brane_type_id",
        "facet_id",
        "facet_declaration_digest",
    }
)
_ROUTE_FIELDS = frozenset(
    {
        "route_kind",
        "source_plugin_id",
        "source_plugin_version",
        "source_manifest_digest",
        "source_runtime",
        "authority_kind",
        "authority_mode_id",
        "authority_id",
        "authority_binding_digest",
        "settings",
        "connection",
        "query_mode",
        "query_space",
        "provider_id",
        "provider_plugin_id",
        "provider_class",
        "provider_plugin_version",
        "provider_manifest_digest",
        "provider_runtime_artifact_digest",
        "contract_id",
        "contract_digest",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "corpus_id",
        "corpus_revision",
        "destination",
        "ranking",
        "route_digest",
    }
)
_SOURCE_RUNTIME_FIELDS = {
    "none": frozenset({"kind"}),
    "artifact": frozenset({"kind", "artifact_digest"}),
}
_SETTINGS_FIELDS = {
    "none": frozenset({"kind"}),
    "default_without_record": frozenset({"kind"}),
    "revision": frozenset({"kind", "revision"}),
}
_CONNECTION_FIELDS = {
    "none": frozenset({"kind"}),
    "bound": frozenset({"kind", "binding_digest"}),
}
_QUERY_SPACE_FIELDS = {
    "provider_private": frozenset({"kind"}),
    "vector_space": frozenset({"kind", "vector_space_digest"}),
}
_RANKING_FIELDS = frozenset(
    {
        "algorithm_id",
        "algorithm_digest",
        "index_generation",
        "ranking_space_id",
        "ranking_space_digest",
        "rerank_rule_digest",
    }
)
_RESPONSE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "route_digest",
        "state",
        "coverage",
        "freshness",
        "corpus_revision",
        "indexed_through_revision",
        "provider_trace",
        "claims",
    }
)
_PROVIDER_TRACE_FIELDS = frozenset(
    {
        "authority_id",
        "provider_id",
        "provider_plugin_id",
        "provider_class",
        "provider_runtime_artifact_digest",
        "contract_id",
        "contract_digest",
        "algorithm_id",
        "algorithm_digest",
        "corpus_id",
        "index_generation",
        "ranking_space_id",
        "ranking_space_digest",
        "rerank_rule_digest",
    }
)
_CLAIM_REQUIRED_FIELDS = frozenset(
    {"rank", "target", "facet", "presentable_parent", "source_lineage", "evidence", "basis"}
)
_CLAIM_FIELDS = _CLAIM_REQUIRED_FIELDS | frozenset({"score", "priority", "context_match"})
_BRANE_REF_FIELDS = frozenset(
    {
        "authority_id",
        "brane_type_id",
        "brane_id",
        "version_brane_type_id",
        "version_brane_id",
    }
)
_FACET_FIELDS = frozenset({"source_plugin_id", "facet_id", "facet_declaration_digest"})
_LINEAGE_FIELDS = frozenset({"relation_type_id", "source"})
_EVIDENCE_FIELDS = frozenset({"evidence_type_id", "evidence_digest"})
_BASIS_FIELDS = frozenset(
    {
        "provider_id",
        "algorithm_digest",
        "corpus_id",
        "index_generation",
        "ranking_space_digest",
        "corpus_revision",
        "indexed_through_revision",
        "coverage",
        "freshness",
    }
)
_SCORE_FIELDS = frozenset(
    {
        "value",
        "ranking_space_id",
        "ranking_space_digest",
        "score_semantics_id",
        "score_semantics_digest",
    }
)

_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_VERSION_PATTERN = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
_CANONICAL_DECIMAL_PATTERN = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?")


class RelevanceQueryContractValidationError(ValueError):
    """Raised when relevance.query.v1 payloads violate the closed contract."""


def _validate_vector_data(value: Any, *, dimensions: int) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > MAX_RELEVANCE_QUERY_VECTOR_DATA_CHARACTERS
    ):
        raise RelevanceQueryContractValidationError("host vector data is invalid.")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RelevanceQueryContractValidationError("host vector data is invalid.") from exc
    if len(decoded) != dimensions * 4:
        raise RelevanceQueryContractValidationError(
            "host vector data does not match the declared dimensions."
        )
    if base64.b64encode(decoded).decode("ascii") != value:
        raise RelevanceQueryContractValidationError(
            "host vector data must use canonical base64 encoding."
        )
    try:
        floats = struct.unpack(f"<{dimensions}f", decoded)
    except struct.error as exc:
        raise RelevanceQueryContractValidationError("host vector data is invalid.") from exc
    if any(not math.isfinite(item) for item in floats):
        raise RelevanceQueryContractValidationError(
            "host vector data must contain only finite float32 values."
        )
    return value


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RelevanceQueryContractValidationError(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise RelevanceQueryContractValidationError(f"{field_name} must be an object.")
    return compatible


def _exact_fields(value: Mapping[str, Any], fields: frozenset[str], field_name: str) -> None:
    if frozenset(value) != fields:
        raise RelevanceQueryContractValidationError(f"{field_name} fields are invalid.")


def _schema(value: Mapping[str, Any], *, schema_id: str, field_name: str) -> None:
    if value.get("schema_id") != schema_id:
        raise RelevanceQueryContractValidationError(
            f"relevance query {field_name} schema_id is unsupported."
        )
    if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise RelevanceQueryContractValidationError(
            f"relevance query {field_name} schema_version is unsupported."
        )


def _identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.") from exc
    if len(encoded) > 255:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _authority_id(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical plugin/mode authority coordinate."
        )
    coordinates = value.split("/")
    if len(coordinates) != 2:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical plugin/mode authority coordinate."
        )
    try:
        _identifier(f"{field_name}.plugin_id", coordinates[0])
        _identifier(f"{field_name}.mode_id", coordinates[1])
    except RelevanceQueryContractValidationError as exc:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical plugin/mode authority coordinate."
        ) from exc
    return value


def _plugin_version(field_name: str, value: Any) -> str:
    if type(value) is not str or len(value) > 64 or _VERSION_PATTERN.fullmatch(value) is None:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if parsed.variant != uuid.RFC_4122 or str(parsed) != value:
        raise RelevanceQueryContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _bounded_unpadded_string(field_name: str, value: Any, *, maximum: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.") from exc
    if b"\x00" in encoded or len(encoded) > maximum:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _brane_id(field_name: str, value: Any) -> str:
    return _bounded_unpadded_string(field_name, value, maximum=255)


def _bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_characters: int,
) -> str:
    if type(value) is not str or not value or len(value) > maximum_characters:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.") from exc
    if b"\x00" in encoded:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _bounded_sequence(value: Any, field_name: str, *, maximum: int) -> tuple[Any, ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise RelevanceQueryContractValidationError(f"{field_name} must be an array.")
    if len(value) > maximum:
        raise RelevanceQueryContractValidationError(f"{field_name} exceeds its item bound.")
    return tuple(value)


def _enum(field_name: str, value: Any, choices: frozenset[str]) -> str:
    if type(value) is not str or value not in choices:
        raise RelevanceQueryContractValidationError(f"{field_name} is unsupported.")
    return value


def _positive_bounded_integer(field_name: str, value: Any, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _nonnegative_bounded_integer(field_name: str, value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_RELEVANCE_QUERY_JSON_SAFE_INTEGER:
        raise RelevanceQueryContractValidationError(f"{field_name} is invalid.")
    return value


def _canonical_byte_limit(value: Any, *, maximum: int, field_name: str) -> None:
    try:
        encoded = canonical_json_bytes(value)
    except Exception as exc:
        raise RelevanceQueryContractValidationError(
            f"relevance query {field_name} could not be encoded."
        ) from exc
    if len(encoded) > maximum:
        raise RelevanceQueryContractValidationError(
            f"relevance query {field_name} exceeds the canonical byte limit."
        )
