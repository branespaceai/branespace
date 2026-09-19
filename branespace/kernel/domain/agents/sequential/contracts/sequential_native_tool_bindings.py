"""Exact content-free bindings for optional sequential native-tool roles."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.capabilities.image_generation import (
    IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID as IMAGE_GENERATE_V1_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.tools.capabilities.image_generation import (
    IMAGE_GENERATE_CONTRACT_DIGEST as IMAGE_GENERATE_V1_CONTRACT_DIGEST,
)
from branespace.kernel.domain.tools.capabilities.image_generation import (
    IMAGE_GENERATE_CONTRACT_ID as IMAGE_GENERATE_V1_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID,
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID,
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)

SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1 = (
    "agent.run.sequential.image_generation_binding.v1"
)
SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID = "agent.run.sequential.image_generation_binding.v2"
SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID = "agent.run.sequential.web_search_binding.v1"
SEQUENTIAL_NATIVE_TOOL_BINDING_DIGEST_PROTOCOL = (
    "agent.run.sequential.native_tool_binding_digest.v1"
)

_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "capability_name",
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)
_DIGEST_FIELDS = frozenset(
    {
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_digest",
        "runtime_sidecar_contract_digest",
        "authority_scope_digest",
    }
)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_MAX_TEXT_UTF8_BYTES = 255
_CONTRACTS_BY_SCHEMA_ID = {
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1: (
        1,
        IMAGE_GENERATE_CAPABILITY_NAME,
        SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1,
        IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
        IMAGE_GENERATE_V1_CONTRACT_ID,
        IMAGE_GENERATE_V1_CONTRACT_DIGEST,
        IMAGE_GENERATE_V1_AUTHORITY_SCOPE_SCHEMA_ID,
    ),
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID: (
        2,
        IMAGE_GENERATE_CAPABILITY_NAME,
        SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
        IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
        IMAGE_GENERATE_CONTRACT_ID,
        IMAGE_GENERATE_CONTRACT_DIGEST,
        IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID,
    ),
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID: (
        1,
        WEB_SEARCH_CAPABILITY_NAME,
        SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
        WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
        WEB_SEARCH_CONTRACT_ID,
        WEB_SEARCH_CONTRACT_DIGEST,
        WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID,
    ),
}


class SequentialNativeToolBindingValidationError(ValueError):
    """Raised when a native-tool role binding is not exact."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialNativeToolBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_sequential_native_tool_binding(self.payload))

    @property
    def digest(self) -> str:
        return sequential_native_tool_binding_digest(self)


def validate_sequential_native_tool_binding(payload: Any) -> Mapping[str, Any]:
    try:
        exact = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise SequentialNativeToolBindingValidationError(
            "native-tool binding must be JSON-compatible."
        ) from exc
    if not isinstance(exact, dict) or set(exact) != _FIELDS:
        raise SequentialNativeToolBindingValidationError(
            "native-tool binding fields are not exact."
        )
    try:
        (
            schema_version,
            capability_name,
            schema_id,
            steward,
            contract_id,
            contract_digest,
            authority_schema_id,
        ) = _CONTRACTS_BY_SCHEMA_ID[exact["schema_id"]]
    except (KeyError, TypeError) as exc:
        raise SequentialNativeToolBindingValidationError(
            "native-tool binding capability is unsupported."
        ) from exc
    _literal("capability_name", exact["capability_name"], capability_name)
    if exact["schema_version"] != schema_version or type(exact["schema_version"]) is not int:
        raise SequentialNativeToolBindingValidationError(
            "native-tool binding schema version is invalid."
        )
    for field_name in (
        _FIELDS
        - _DIGEST_FIELDS
        - {
            "schema_id",
            "schema_version",
            "connection_type_id",
        }
    ):
        _text(field_name, exact[field_name])
    for field_name in _DIGEST_FIELDS:
        if (
            type(exact[field_name]) is not str
            or _SHA256_PATTERN.fullmatch(exact[field_name]) is None
        ):
            raise SequentialNativeToolBindingValidationError(
                f"{field_name} must be a canonical SHA-256 digest."
            )
    if exact["connection_type_id"] is not None:
        _text("connection_type_id", exact["connection_type_id"])
    for field_name in ("contract_steward_plugin_id", "runtime_sidecar_steward_plugin_id"):
        _literal(field_name, exact[field_name], steward)
    for field_name in ("contract_id", "runtime_sidecar_contract_id"):
        _literal(field_name, exact[field_name], contract_id)
    for field_name in ("contract_digest", "runtime_sidecar_contract_digest"):
        _literal(field_name, exact[field_name], contract_digest)
    _literal(
        "authority_scope_schema_id",
        exact["authority_scope_schema_id"],
        authority_schema_id,
    )
    return freeze_json_like(exact)


def sequential_native_tool_binding_digest(
    binding: SequentialNativeToolBinding | Mapping[str, Any],
) -> str:
    payload = binding.payload if isinstance(binding, SequentialNativeToolBinding) else binding
    exact = validate_sequential_native_tool_binding(payload)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_NATIVE_TOOL_BINDING_DIGEST_PROTOCOL,
        "binding": exact,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _literal(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise SequentialNativeToolBindingValidationError(f"{field_name} is invalid.")


def _text(field_name: str, value: Any) -> None:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise SequentialNativeToolBindingValidationError(f"{field_name} is invalid.")


__all__ = (
    "SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID",
    "SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1",
    "SEQUENTIAL_NATIVE_TOOL_BINDING_DIGEST_PROTOCOL",
    "SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID",
    "SequentialNativeToolBinding",
    "SequentialNativeToolBindingValidationError",
    "sequential_native_tool_binding_digest",
    "validate_sequential_native_tool_binding",
)
