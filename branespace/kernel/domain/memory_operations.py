from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.permissions import RiskClass

MEMORY_OBSERVE_CAPABILITY_NAME = "memory.observe"
MEMORY_OBSERVE_CONTRACT_ID = "memory.observe.v1"
MEMORY_OBSERVE_SEMANTIC_PROFILE_ID = "memory.observe.semantics.v1"
MEMORY_OBSERVE_REQUEST_SCHEMA_ID = "memory.observe.request.v1"
MEMORY_OBSERVE_RESPONSE_SCHEMA_ID = "memory.observe.response.v1"
# Provider declarations/descriptors must match these invariants; they grant no authority.
MEMORY_OBSERVE_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_RECALL_CAPABILITY_NAME = "memory.recall"
MEMORY_RECALL_CONTRACT_ID = "memory.recall.v1"
MEMORY_RECALL_SEMANTIC_PROFILE_ID = "memory.recall.semantics.v1"
MEMORY_RECALL_REQUEST_SCHEMA_ID = "memory.recall.request.v1"
MEMORY_RECALL_RESPONSE_SCHEMA_ID = "memory.recall.response.v1"
MEMORY_RECALL_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_REVECTORIZE_CAPABILITY_NAME = "memory.revectorize"
MEMORY_REVECTORIZE_CONTRACT_ID = "memory.revectorize.v1"
MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_REVECTORIZE_CONTRACT_DIGEST = (
    "sha256:10a230850fc18d55f2ffb085134d9ab51ffb21d8e0de3ed01b110a7fa92dbbb9"
)
MEMORY_REVECTORIZE_SEMANTIC_PROFILE_ID = "memory.revectorize.semantics.v1"
MEMORY_REVECTORIZE_REQUEST_SCHEMA_ID = "memory.revectorize.request.v1"
MEMORY_REVECTORIZE_RESPONSE_SCHEMA_ID = "memory.revectorize.response.v1"
MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_OPERATION_SCHEMA_VERSION = 1
MEMORY_MAX_INPUT_COUNT = 64
MEMORY_MAX_INPUT_TEXT_CHARACTERS = 32_768
MEMORY_MAX_INPUT_UTF8_BYTES = 8_388_608
MEMORY_RECALL_MAX_ITEM_COUNT = 32
MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS = 8_192
MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES = 1_048_576

_TEXT_REQUEST_FIELDS = frozenset(("schema_version", "input"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_OBSERVE_RESPONSE_FIELDS = frozenset(("schema_version", "disposition"))
_OBSERVE_DISPOSITIONS = frozenset(("retained", "declined"))
_RECALL_RESPONSE_FIELDS = frozenset(("schema_version", "items"))
_RECALL_ITEM_FIELDS = frozenset(("text",))
_REVECTORIZE_REQUEST_FIELDS = frozenset(("schema_version",))
_REVECTORIZE_RESPONSE_FIELDS = frozenset(("schema_version", "outcome"))
_REVECTORIZE_OUTCOMES = frozenset(("activated", "already_active"))


class MemoryOperationContractValidationError(ValueError):
    """Raised when a Memory operation payload violates its closed v1 contract."""


class MemorySettingsActionHostCommandName(StrEnum):
    """Host-owned commands that may be projected from recognized Memory actions."""

    START_REVECTORIZATION = "kernel.memory_revectorizations.start"


@dataclass(frozen=True, repr=False)
class MemoryObserveRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_observe_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True, repr=False)
class MemoryObserveResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_observe_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveResponse:
        return cls(payload)

    @property
    def disposition(self) -> str:
        return self.payload["disposition"]


@dataclass(frozen=True, repr=False)
class MemoryRecallRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_recall_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True, repr=False)
class MemoryRecallResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_recall_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallResponse:
        return cls(payload)

    @property
    def text_items(self) -> tuple[str, ...]:
        return tuple(item["text"] for item in self.payload["items"])


@dataclass(frozen=True, repr=False)
class MemoryRevectorizeRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeRequest:
        return cls(payload)


@dataclass(frozen=True, repr=False)
class MemoryRevectorizeResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeResponse:
        return cls(payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]


def validate_memory_observe_request_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_text_request(payload, field_name="memory observe request")


def validate_memory_observe_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory observe response")
    _require_exact_fields(
        contract_payload,
        _OBSERVE_RESPONSE_FIELDS,
        "memory observe response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory observe response")
    disposition = contract_payload["disposition"]
    if not isinstance(disposition, str) or disposition not in _OBSERVE_DISPOSITIONS:
        raise MemoryOperationContractValidationError(
            "memory observe response disposition is unsupported."
        )
    return freeze_json_like(contract_payload)


def validate_memory_recall_request_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_text_request(payload, field_name="memory recall request")


def validate_memory_recall_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory recall response")
    _require_exact_fields(
        contract_payload,
        _RECALL_RESPONSE_FIELDS,
        "memory recall response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory recall response")

    items = contract_payload["items"]
    if not isinstance(items, list):
        raise MemoryOperationContractValidationError(
            "memory recall response items must be an array."
        )
    if len(items) > MEMORY_RECALL_MAX_ITEM_COUNT:
        raise MemoryOperationContractValidationError(
            "memory recall response item cardinality exceeds the supported range."
        )

    aggregate_utf8_bytes = 0
    for item in items:
        if not isinstance(item, Mapping):
            raise MemoryOperationContractValidationError(
                "memory recall response items must contain objects."
            )
        _require_exact_fields(item, _RECALL_ITEM_FIELDS, "memory recall response item")
        text = item["text"]
        if not isinstance(text, str):
            raise MemoryOperationContractValidationError(
                "memory recall response item text must be a string."
            )
        _require_unicode_scalar_string(text, "memory recall response item text")
        if not 1 <= len(text) <= MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS:
            raise MemoryOperationContractValidationError(
                "memory recall response item text length is outside the supported range."
            )
        aggregate_utf8_bytes += len(text.encode("utf-8"))
        if aggregate_utf8_bytes > MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES:
            raise MemoryOperationContractValidationError(
                "memory recall response exceeds the aggregate UTF-8 byte limit."
            )
    return freeze_json_like(contract_payload)


def validate_memory_revectorize_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory revectorize request")
    _require_exact_fields(
        contract_payload,
        _REVECTORIZE_REQUEST_FIELDS,
        "memory revectorize request",
    )
    _require_schema_version(contract_payload["schema_version"], "memory revectorize request")
    return freeze_json_like(contract_payload)


def validate_memory_revectorize_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory revectorize response")
    _require_exact_fields(
        contract_payload,
        _REVECTORIZE_RESPONSE_FIELDS,
        "memory revectorize response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory revectorize response")
    outcome = contract_payload["outcome"]
    if not isinstance(outcome, str) or outcome not in _REVECTORIZE_OUTCOMES:
        raise MemoryOperationContractValidationError(
            "memory revectorize response outcome is unsupported."
        )
    return freeze_json_like(contract_payload)


def _validate_text_request(payload: Any, *, field_name: str) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, field_name)
    _require_exact_fields(contract_payload, _TEXT_REQUEST_FIELDS, field_name)
    _require_schema_version(contract_payload["schema_version"], field_name)

    inputs = contract_payload["input"]
    if not isinstance(inputs, list):
        raise MemoryOperationContractValidationError(f"{field_name} input must be an array.")
    if not 1 <= len(inputs) <= MEMORY_MAX_INPUT_COUNT:
        raise MemoryOperationContractValidationError(
            f"{field_name} input cardinality is outside the supported range."
        )

    aggregate_utf8_bytes = 0
    for block in inputs:
        if not isinstance(block, Mapping):
            raise MemoryOperationContractValidationError(
                f"{field_name} input blocks must be objects."
            )
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} input block")
        if block["type"] != "text":
            raise MemoryOperationContractValidationError(
                f"{field_name} input block type is unsupported."
            )
        text = block["text"]
        if not isinstance(text, str):
            raise MemoryOperationContractValidationError(
                f"{field_name} input block text must be a string."
            )
        _require_unicode_scalar_string(text, f"{field_name} input block text")
        if not 1 <= len(text) <= MEMORY_MAX_INPUT_TEXT_CHARACTERS:
            raise MemoryOperationContractValidationError(
                f"{field_name} input block text length is outside the supported range."
            )
        aggregate_utf8_bytes += len(text.encode("utf-8"))
        if aggregate_utf8_bytes > MEMORY_MAX_INPUT_UTF8_BYTES:
            raise MemoryOperationContractValidationError(
                f"{field_name} input exceeds the aggregate UTF-8 byte limit."
            )
    return freeze_json_like(contract_payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryOperationContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MemoryOperationContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryOperationContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryOperationContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, field_name: str) -> None:
    if not _is_int(value) or value != MEMORY_OPERATION_SCHEMA_VERSION:
        raise MemoryOperationContractValidationError(f"{field_name} schema_version is unsupported.")


def _require_unicode_scalar_string(value: str, field_name: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise MemoryOperationContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
