from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MEMORY_ITEMS_QUERY_CAPABILITY_NAME = "memory.items.query"
MEMORY_ITEMS_QUERY_CONTRACT_ID = "memory.items.query.v1"
MEMORY_ITEMS_QUERY_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_ITEMS_QUERY_CONTRACT_DIGEST = (
    "sha256:9500ce73effefa0c0189a49e807a33385eb7590ec630b0432184398eedb6d09e"
)
MEMORY_ITEMS_QUERY_SEMANTIC_PROFILE_ID = "memory.items.query.semantics.v1"
MEMORY_ITEMS_QUERY_REQUEST_SCHEMA_ID = "memory.items.query.request.v1"
MEMORY_ITEMS_QUERY_RESPONSE_SCHEMA_ID = "memory.items.query.response.v1"
MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_ITEM_FORGET_CAPABILITY_NAME = "memory.item.forget"
MEMORY_ITEM_FORGET_CONTRACT_ID = "memory.item.forget.v1"
MEMORY_ITEM_FORGET_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_ITEM_FORGET_CONTRACT_DIGEST = (
    "sha256:bc10f9fbff875ecbf0bd5f0a0c6e20139a9a8120d1e7cf713ada172fae7d2f41"
)
MEMORY_ITEM_FORGET_SEMANTIC_PROFILE_ID = "memory.item.forget.semantics.v1"
MEMORY_ITEM_FORGET_REQUEST_SCHEMA_ID = "memory.item.forget.request.v1"
MEMORY_ITEM_FORGET_RESPONSE_SCHEMA_ID = "memory.item.forget.response.v1"
MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS = RiskClass.HIGH
MEMORY_MANAGEMENT_SCHEMA_VERSION = 1
MEMORY_ITEMS_QUERY_MAX_LIMIT = 50
MEMORY_ITEMS_QUERY_MAX_SEARCH_CHARACTERS = 256
MEMORY_ITEMS_QUERY_MAX_CURSOR_CHARACTERS = 512
MEMORY_MANAGEMENT_MAX_IDENTIFIER_CHARACTERS = 255
MEMORY_MANAGEMENT_MAX_TEXT_CHARACTERS = 8_192
MEMORY_MANAGEMENT_MAX_SAFE_INTEGER = 9_007_199_254_740_991
MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES = 1_048_576

_QUERY_REQUEST_REQUIRED_FIELDS = frozenset(("schema_version", "limit"))
_QUERY_REQUEST_OPTIONAL_FIELDS = frozenset(("search", "cursor"))
_QUERY_RESPONSE_REQUIRED_FIELDS = frozenset(("schema_version", "items"))
_QUERY_RESPONSE_OPTIONAL_FIELDS = frozenset(("next_cursor",))
_QUERY_ITEM_FIELDS = frozenset(
    (
        "memory_id",
        "memory_scope_id",
        "revision",
        "retained_sequence",
        "text",
    )
)
_FORGET_REQUEST_FIELDS = frozenset(
    (
        "schema_version",
        "action_id",
        "memory_id",
        "memory_scope_id",
        "expected_revision",
    )
)
_FORGET_RESPONSE_FIELDS = frozenset(("schema_version", "outcome"))
_FORGET_OUTCOMES = frozenset(
    (
        "forgotten",
        "already_forgotten",
        "not_found",
        "revision_conflict",
        "revectorization_in_progress",
    )
)


class MemoryManagementContractValidationError(ValueError):
    """Raised when a Memory management payload violates its closed v1 contract."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryItemsQueryRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_memory_items_query_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryItemsQueryRequest:
        return cls(payload)

    @property
    def limit(self) -> int:
        return self.payload["limit"]

    @property
    def search(self) -> str | None:
        return self.payload.get("search")

    @property
    def cursor(self) -> str | None:
        return self.payload.get("cursor")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryItemsQueryResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_items_query_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryItemsQueryResponse:
        return cls(payload)

    @property
    def items(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["items"])

    @property
    def next_cursor(self) -> str | None:
        return self.payload.get("next_cursor")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryItemForgetRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_memory_item_forget_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryItemForgetRequest:
        return cls(payload)

    @property
    def action_id(self) -> str:
        return self.payload["action_id"]


@dataclass(frozen=True, slots=True, repr=False)
class MemoryItemForgetResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_item_forget_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryItemForgetResponse:
        return cls(payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]


def validate_memory_items_query_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory items query request")
    _require_required_and_optional_fields(
        contract_payload,
        required=_QUERY_REQUEST_REQUIRED_FIELDS,
        optional=_QUERY_REQUEST_OPTIONAL_FIELDS,
        field_name="memory items query request",
    )
    _require_schema_version(contract_payload["schema_version"], "memory items query request")
    _require_positive_integer(
        contract_payload["limit"],
        "memory items query request limit",
        maximum=MEMORY_ITEMS_QUERY_MAX_LIMIT,
    )
    if "search" in contract_payload:
        _require_scalar_string(
            contract_payload["search"],
            "memory items query request search",
            maximum=MEMORY_ITEMS_QUERY_MAX_SEARCH_CHARACTERS,
        )
    if "cursor" in contract_payload:
        _require_unpadded_scalar_string(
            contract_payload["cursor"],
            "memory items query request cursor",
            maximum=MEMORY_ITEMS_QUERY_MAX_CURSOR_CHARACTERS,
        )
    return freeze_json_like(contract_payload)


def validate_memory_items_query_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory items query response")
    _require_required_and_optional_fields(
        contract_payload,
        required=_QUERY_RESPONSE_REQUIRED_FIELDS,
        optional=_QUERY_RESPONSE_OPTIONAL_FIELDS,
        field_name="memory items query response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory items query response")
    items = contract_payload["items"]
    if type(items) is not list:
        raise MemoryManagementContractValidationError(
            "memory items query response items must be an array."
        )
    if len(items) > MEMORY_ITEMS_QUERY_MAX_LIMIT:
        raise MemoryManagementContractValidationError(
            "memory items query response item cardinality exceeds the supported range."
        )
    for item in items:
        if not isinstance(item, Mapping):
            raise MemoryManagementContractValidationError(
                "memory items query response items must contain objects."
            )
        _require_exact_fields(item, _QUERY_ITEM_FIELDS, "memory items query response item")
        _require_identifier(item["memory_id"], "memory items query response memory_id")
        _require_identifier(
            item["memory_scope_id"],
            "memory items query response memory_scope_id",
        )
        _require_positive_integer(
            item["revision"],
            "memory items query response revision",
            maximum=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        _require_positive_integer(
            item["retained_sequence"],
            "memory items query response retained_sequence",
            maximum=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        _require_scalar_string(
            item["text"],
            "memory items query response text",
            maximum=MEMORY_MANAGEMENT_MAX_TEXT_CHARACTERS,
        )
    if "next_cursor" in contract_payload:
        _require_unpadded_scalar_string(
            contract_payload["next_cursor"],
            "memory items query response next_cursor",
            maximum=MEMORY_ITEMS_QUERY_MAX_CURSOR_CHARACTERS,
        )
    if len(canonical_json_bytes(contract_payload)) > MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES:
        raise MemoryManagementContractValidationError(
            "memory items query response exceeds the aggregate UTF-8 byte limit."
        )
    return freeze_json_like(contract_payload)


def validate_memory_item_forget_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory item forget request")
    _require_exact_fields(contract_payload, _FORGET_REQUEST_FIELDS, "memory item forget request")
    _require_schema_version(contract_payload["schema_version"], "memory item forget request")
    _require_canonical_uuid(contract_payload["action_id"], "memory item forget request action_id")
    _require_identifier(contract_payload["memory_id"], "memory item forget request memory_id")
    _require_identifier(
        contract_payload["memory_scope_id"],
        "memory item forget request memory_scope_id",
    )
    _require_positive_integer(
        contract_payload["expected_revision"],
        "memory item forget request expected_revision",
        maximum=MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
    )
    return freeze_json_like(contract_payload)


def validate_memory_item_forget_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory item forget response")
    _require_exact_fields(
        contract_payload,
        _FORGET_RESPONSE_FIELDS,
        "memory item forget response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory item forget response")
    outcome = contract_payload["outcome"]
    if type(outcome) is not str or outcome not in _FORGET_OUTCOMES:
        raise MemoryManagementContractValidationError(
            "memory item forget response outcome is unsupported."
        )
    return freeze_json_like(contract_payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryManagementContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MemoryManagementContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if type(compatible) is not dict:
        raise MemoryManagementContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_schema_version(value: Any, field_name: str) -> None:
    if type(value) is not int or value != MEMORY_MANAGEMENT_SCHEMA_VERSION:
        raise MemoryManagementContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _require_required_and_optional_fields(
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str],
    field_name: str,
) -> None:
    fields = set(value)
    if not required.issubset(fields) or not fields.issubset(required | optional):
        raise MemoryManagementContractValidationError(f"{field_name} fields are invalid.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryManagementContractValidationError(f"{field_name} fields are invalid.")


def _require_positive_integer(value: Any, field_name: str, *, maximum: int | None = None) -> int:
    if type(value) is not int or value < 1 or (maximum is not None and value > maximum):
        raise MemoryManagementContractValidationError(
            f"{field_name} is outside the supported range."
        )
    return value


def _require_identifier(value: Any, field_name: str) -> str:
    return _require_unpadded_scalar_string(
        value,
        field_name,
        maximum=MEMORY_MANAGEMENT_MAX_IDENTIFIER_CHARACTERS,
    )


def _require_unpadded_scalar_string(value: Any, field_name: str, *, maximum: int) -> str:
    result = _require_scalar_string(value, field_name, maximum=maximum)
    if not is_capability_contract_unpadded(result):
        raise MemoryManagementContractValidationError(f"{field_name} must be unpadded.")
    return result


def _require_scalar_string(value: Any, field_name: str, *, maximum: int) -> str:
    if type(value) is not str or not 1 <= len(value) <= maximum:
        raise MemoryManagementContractValidationError(
            f"{field_name} length is outside the supported range."
        )
    for character in value:
        if 0xD800 <= ord(character) <= 0xDFFF:
            raise MemoryManagementContractValidationError(
                f"{field_name} must contain only Unicode scalar values."
            )
    return value


def _require_canonical_uuid(value: Any, field_name: str) -> str:
    if type(value) is not str:
        raise MemoryManagementContractValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise MemoryManagementContractValidationError(
            f"{field_name} must be a canonical UUID."
        ) from None
    if str(parsed) != value:
        raise MemoryManagementContractValidationError(f"{field_name} must be a canonical UUID.")
    return value


__all__ = (
    "MEMORY_ITEM_FORGET_CAPABILITY_NAME",
    "MEMORY_ITEM_FORGET_CONTRACT_DIGEST",
    "MEMORY_ITEM_FORGET_CONTRACT_ID",
    "MEMORY_ITEM_FORGET_CONTRACT_STEWARD_PLUGIN_ID",
    "MEMORY_ITEM_FORGET_REQUEST_SCHEMA_ID",
    "MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS",
    "MEMORY_ITEM_FORGET_RESPONSE_SCHEMA_ID",
    "MEMORY_ITEMS_QUERY_CAPABILITY_NAME",
    "MEMORY_ITEMS_QUERY_CONTRACT_DIGEST",
    "MEMORY_ITEMS_QUERY_CONTRACT_ID",
    "MEMORY_ITEMS_QUERY_CONTRACT_STEWARD_PLUGIN_ID",
    "MEMORY_ITEMS_QUERY_MAX_CURSOR_CHARACTERS",
    "MEMORY_ITEMS_QUERY_MAX_LIMIT",
    "MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES",
    "MEMORY_ITEMS_QUERY_MAX_SEARCH_CHARACTERS",
    "MEMORY_ITEMS_QUERY_REQUEST_SCHEMA_ID",
    "MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS",
    "MEMORY_ITEMS_QUERY_RESPONSE_SCHEMA_ID",
    "MEMORY_MANAGEMENT_MAX_IDENTIFIER_CHARACTERS",
    "MEMORY_MANAGEMENT_MAX_SAFE_INTEGER",
    "MEMORY_MANAGEMENT_MAX_TEXT_CHARACTERS",
    "MEMORY_MANAGEMENT_SCHEMA_VERSION",
    "MemoryItemForgetRequest",
    "MemoryItemForgetResponse",
    "MemoryItemsQueryRequest",
    "MemoryItemsQueryResponse",
    "MemoryManagementContractValidationError",
    "validate_memory_item_forget_request_payload",
    "validate_memory_item_forget_response_payload",
    "validate_memory_items_query_request_payload",
    "validate_memory_items_query_response_payload",
)
