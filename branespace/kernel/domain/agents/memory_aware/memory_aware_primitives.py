from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
    validate_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    to_json_compatible,
)

AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE = "agent.run.single_move.memory_aware.v1"
AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID = "agent.run.memory_aware.binding.v1"
AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID = (
    "agent.run.memory_aware.runtime_requirement.v1"
)
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.memory_aware.authority_scope.v1"
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID = "agent.run.memory_aware.job_metadata.v1"
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID = "agent.run.memory_aware.move_metadata.v1"
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID = (
    "agent.run.memory_aware.model_inference_intent.v1"
)
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID = "agent.run.memory_aware.failure_closure.v1"

AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE = "agent.run.memory_recall_provider"
AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE = "agent.run.memory_observe_provider"
AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE = "kernel.agent.move.memory_selection.recorded"

AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION = 1

AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS = 0
AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS = 64
AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS = 0
AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS = 64
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS = 1
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS = 1
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS = 1

AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider_id",
        "provider_plugin_id",
        "execution_profile",
        "required_model_role",
        "required_model_capability",
        "memory_recall_role",
        "memory_recall_capability",
        "memory_recall_minimum_participants",
        "memory_recall_maximum_participants",
        "memory_observe_role",
        "memory_observe_capability",
        "memory_observe_minimum_participants",
        "memory_observe_maximum_participants",
        "accepted_base_block_registration_attempts",
        "accepted_bound_recall_callback_attempts",
        "accepted_bound_model_callback_attempts",
    )
)
AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_provider",
        "selected_model_id",
        "model_authority_scope_digest",
        "memory_recall_providers",
        "memory_observe_providers",
        "runtime_requirement_digest",
    )
)
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "agent_provider",
        "execution_profile",
        "model_authority_scope",
        "memory_recall_authority_scopes",
        "memory_observe_authority_scopes",
        "binding_digest",
    )
)
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "memory_recall_providers",
        "memory_observe_providers",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "memory_selection_event_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "request_schema_id",
        "response_schema_id",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_digest",
        "model_authority_scope_digest",
        "failure_reason_code",
        "memory_selection_recorded",
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS = frozenset(
    (
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "recall_attempted",
        "base_block_count",
        "selected_base_block_count",
        "memory_recall_slots",
        "payload_persisted",
        "response_data_persisted",
    )
)

AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE = (
    "memory_aware_context_invalid",
    "memory_recall_failed",
    "memory_recall_authority_denied",
    "memory_recall_unavailable",
    "memory_selection_unavailable",
    "memory_selection_provenance_invalid",
    *AGENT_RUN_FAILURE_REASON_PRECEDENCE,
)
AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES = frozenset(
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE
)

AGENT_RUN_MEMORY_RECALL_SELECTION_SLOT_STATES = frozenset(
    ("contributed", "valid_empty", "optional_failed")
)

_MEMORY_DURABLE_PROVIDER_SLOT_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "participant_ordinal",
        "participant_required",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
)
_MEMORY_SELECTION_SLOT_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "participant_ordinal",
        "participant_required",
        "slot_state",
        "recalled_item_count",
        "selected_item_count",
    )
)

_AGENT_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
    )
)
_MODEL_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_MEMORY_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "binding",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
)
_AGENT_PROVIDER_AUTHORITY_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "provider_class", "direct_egress_class")
)
_MEMORY_PROVIDER_AUTHORITY_FIELDS = frozenset(
    (
        "role",
        "participant_ordinal",
        "participant_required",
        "authority_scope_schema_id",
        "authority_scope",
    )
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_MAX_IDENTIFIER_UTF8_BYTES = 255
_MAX_MODEL_ID_UTF8_BYTES = 255
_MAX_DURABLE_ID_UTF8_BYTES = 255
_MAX_SELECTION_COUNT = 2_147_483_647


class AgentRunMemoryAwareContractValidationError(ValueError):
    """Raised when closed Memory-aware agent-run contract data is invalid."""


def _canonical_digest(payload: Mapping[str, Any], field_name: str) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} digest is invalid."
        ) from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON object.")
    try:
        _require_builtin_json_types(value, active_container_ids=set())
        compatible = to_json_compatible(value)
    except AgentRunMemoryAwareContractValidationError:
        raise
    except JsonValueValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_builtin_json_types(value: Any, *, active_container_ids: set[int]) -> None:
    if value is None or type(value) in {bool, int, float, str}:
        return
    if type(value) is dict or type(value) is MappingProxyType:
        container_id = id(value)
        if container_id in active_container_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run runtime requirement must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for key, nested_value in value.items():
                if type(key) is not str:
                    raise AgentRunMemoryAwareContractValidationError(
                        "Memory-aware agent run runtime requirement keys must be built-in strings."
                    )
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except AgentRunMemoryAwareContractValidationError:
            raise
        except Exception as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run runtime requirement could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    if type(value) is list or type(value) is FrozenJsonArray:
        container_id = id(value)
        if container_id in active_container_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run contract data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for nested_value in value:
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except AgentRunMemoryAwareContractValidationError:
            raise
        except Exception as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run contract data could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    raise AgentRunMemoryAwareContractValidationError(
        "Memory-aware agent run contract values must use exact built-in JSON types."
    )


def _require_json_array(field_name: str, value: Any) -> list[Any]:
    if type(value) is not list:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON array.")
    return value


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} fields are invalid.")


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is unsupported.")


def _require_fixed_integer(field_name: str, value: Any, expected: int) -> None:
    if type(value) is not int or value != expected:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be exactly integer {expected}."
        )


def _require_identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.") from exc
    if len(encoded) > _MAX_IDENTIFIER_UTF8_BYTES:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    return value


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.") from exc
    if len(encoded) > maximum_utf8_bytes:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    try:
        return validate_scope_digest(value)
    except ScopedPermissionValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        ) from exc
