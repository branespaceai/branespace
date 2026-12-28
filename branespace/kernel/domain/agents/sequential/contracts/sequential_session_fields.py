"""Closed fields and scalar validation for sequential session and Job metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"hmac-sha256:[0-9a-f]{64}", re.ASCII)
_MAX_TEXT_UTF8_BYTES = 255

# Shared by current admission and historical Job inspection for binding v1/v2.
# Keep these shapes fixed. New versions need separate fields so old Jobs stay readable.
_BASE_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "capability_name",
        "host_generation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_contract_steward_plugin_id",
        "agent_contract_id",
        "agent_contract_digest",
        "agent_runtime_sidecar_steward_plugin_id",
        "agent_runtime_sidecar_contract_id",
        "agent_runtime_sidecar_contract_digest",
        "agent_worker_handler_facet_id",
        "agent_settings_revision",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "model_manifest_digest",
        "model_runtime_artifact_revision",
        "model_contract_steward_plugin_id",
        "model_contract_id",
        "model_contract_digest",
        "model_runtime_sidecar_steward_plugin_id",
        "model_runtime_sidecar_contract_id",
        "model_runtime_sidecar_contract_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "memory_mode",
        "memory_plugin_id",
        "memory_scope_id",
        "memory_scope_digest",
        "memory_recall_provider_id",
        "memory_recall_binding_digest",
        "memory_recall_authority_scope_digest",
        "memory_observe_provider_id",
        "memory_observe_binding_digest",
        "memory_observe_authority_scope_digest",
        "memory_recipient_id",
        "memory_downstream_flow_id",
        "memory_policy_id",
        "memory_limits_id",
        "memory_recall_dependency_id",
        "memory_observe_dependency_id",
        "computer_binding",
        "computer_output_flow_id",
        "runtime_requirement_digest",
    }
)
_TOOL_BINDING_FIELDS = frozenset({"image_generation_binding", "web_search_binding"})
_FUNCTION_TOOL_BINDING_FIELDS = frozenset(
    {"function_tool_bindings", "function_tool_binding_set_digest", "model_tools_authority_scope"}
)
_MEMORY_FIELDS = (
    "memory_plugin_id",
    "memory_scope_id",
    "memory_scope_digest",
    "memory_recall_provider_id",
    "memory_recall_binding_digest",
    "memory_recall_authority_scope_digest",
    "memory_observe_provider_id",
    "memory_observe_binding_digest",
    "memory_observe_authority_scope_digest",
    "memory_recipient_id",
    "memory_downstream_flow_id",
    "memory_policy_id",
    "memory_limits_id",
    "memory_recall_dependency_id",
    "memory_observe_dependency_id",
)
_COMPUTER_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "profile_id",
        "capability_name",
        "host_generation_id",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "resource_reference",
        "provider_resource_id",
        "resource_descriptor_revision",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "platform_family",
        "principal_class",
        "principal_digest",
        "trust_class",
        "containment",
        "policy_digest",
        "limits_digest",
    }
)
_JOB_METADATA_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "plan_commitment",
        "payload_persisted",
        "response_data_persisted",
    }
)
_BINDING_DIGEST_FIELDS = frozenset(
    {
        "agent_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_contract_digest",
        "agent_runtime_sidecar_contract_digest",
        "model_manifest_digest",
        "model_runtime_artifact_revision",
        "model_contract_digest",
        "model_runtime_sidecar_contract_digest",
        "model_authority_scope_digest",
        "runtime_requirement_digest",
    }
)
_COMPUTER_DIGEST_FIELDS = frozenset(
    {
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_digest",
        "runtime_sidecar_contract_digest",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "principal_digest",
        "policy_digest",
        "limits_digest",
    }
)


class SequentialAgentSessionMetadataValidationError(ValueError):
    """Raised when content-free sequential session metadata is not exact."""


def _json_object(value: Any, label: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SequentialAgentSessionMetadataValidationError(
            f"{label} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SequentialAgentSessionMetadataValidationError(f"{label} must be an object.")
    return compatible


def _require_exact_fields(value: Mapping[str, Any], fields: frozenset[str], label: str) -> None:
    if set(value) != fields:
        raise SequentialAgentSessionMetadataValidationError(f"{label} fields are not exact.")


def _require_literal(field_name: str, value: Any, expected: str) -> str:
    if type(value) is not str or value != expected:
        raise SequentialAgentSessionMetadataValidationError(f"{field_name} must be {expected}.")
    return value


def _require_version(value: Any) -> int:
    if type(value) is not int or value != 1:
        raise SequentialAgentSessionMetadataValidationError("schema_version must be 1.")
    return value


def _require_text(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise SequentialAgentSessionMetadataValidationError(f"{field_name} is invalid.")
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    message = f"{field_name} must be a canonical RFC 4122 UUID."
    if type(value) is not str:
        raise SequentialAgentSessionMetadataValidationError(message)
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialAgentSessionMetadataValidationError(message) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialAgentSessionMetadataValidationError(message)
    return value


def _require_contract_identity(
    *,
    payload: Mapping[str, Any],
    prefix: str,
    steward: str,
    contract_id: str,
    digest: str,
) -> None:
    _require_literal(f"{prefix}_steward_plugin_id", payload[f"{prefix}_steward_plugin_id"], steward)
    identity_stem = f"{prefix}_contract" if "sidecar" in prefix else prefix
    _require_literal(f"{identity_stem}_id", payload[f"{identity_stem}_id"], contract_id)
    _require_literal(f"{identity_stem}_digest", payload[f"{identity_stem}_digest"], digest)
