from __future__ import annotations

from collections.abc import (
    Iterable,
    Mapping,
)
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
    validate_scope_digest,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

AGENT_RUN_CAPABILITY_NAME = "agent.run"
AGENT_RUN_EXECUTION_PROFILE = "agent.run.single_move.model_only.v1"
AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE = AGENT_RUN_EXECUTION_PROFILE
AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE = "agent.run.single_move.contextual.v1"
AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE = (
    "agent.run.single_move.conversation_history.model_only.v1"
)
AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE = (
    "agent.run.single_move.conversation_history.contextual.v1"
)
AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE = (
    "agent.run.single_move.conversation_artifacts.model_only.v1"
)
AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE = (
    "agent.run.single_move.conversation_artifacts.contextual.v1"
)
AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.contextual_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_contextual_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2 = (
    "agent.run.sequential.conversation_tools_trusted_host.v2"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3 = (
    "agent.run.sequential.conversation_tools_trusted_host.v3"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_tools_trusted_host.v4"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
)
AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    )
)
AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    )
)
# Generic durable-record classification retains every published sequential
# identity; live admission uses AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES.
AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES = (
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
    | {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    }
)
AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    )
)
AGENT_RUN_RETIRED_SINGLE_MOVE_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    )
)
AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES = (
    AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES | AGENT_RUN_RETIRED_SINGLE_MOVE_EXECUTION_PROFILES
)


def agent_run_execution_profile_is_contextual(execution_profile: str) -> bool:
    return execution_profile in {
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }


def agent_run_execution_profile_uses_conversation_history(
    execution_profile: str,
) -> bool:
    return execution_profile in {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }


def agent_run_execution_profile_authors_artifacts(execution_profile: str) -> bool:
    return execution_profile in {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }


def agent_run_execution_profile_is_sequential(execution_profile: str) -> bool:
    return execution_profile in AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES


def agent_run_execution_profile_is_live_sequential(execution_profile: str) -> bool:
    return execution_profile in AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES


AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.authority_scope.v1"
AGENT_RUN_BINDING_SCHEMA_ID = "agent.run.binding.v1"
AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID = "agent.run.runtime_requirement.v1"
AGENT_RUN_REQUEST_SCHEMA_ID = "agent.run.request.v1"
AGENT_RUN_CONTEXTUAL_REQUEST_SCHEMA_ID = "agent.run.contextual.request.v1"
AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID = "agent.run.request.sequential_contextual.v1"
AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID_V1 = (
    "agent.run.request.sequential_conversation.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V1 = (
    "agent.run.request.sequential_conversation_contextual.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID = "agent.run.request.sequential_conversation.v2"
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID_V2 = (
    "agent.run.request.sequential_conversation_contextual.v2"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID = (
    "agent.run.request.sequential_conversation_contextual.v3"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_OPTIONAL_CONTEXTUAL_REQUEST_SCHEMA_ID = (
    "agent.run.request.sequential_conversation_contextual.v4"
)
AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID = "agent.run.provider_result.v1"
AGENT_RUN_RESPONSE_SCHEMA_ID = "agent.run.response.v1"
AGENT_RUN_JOB_METADATA_SCHEMA_ID = "agent.run.job_metadata.v1"
AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID = "agent.run.job_metadata.v2"
AGENT_RUN_MOVE_METADATA_SCHEMA_ID = "agent.run.move_metadata.v1"
AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID = "agent.run.model_inference_intent.v1"
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID = "agent.run.model_inference_intent.v2"
AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID = "agent.run.failure_closure.v1"
AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID = "agent.run.failure_closure.v2"
AGENT_RUN_INITIATOR_SCHEMA_ID = "agent.run.initiator.v1"

AGENT_RUN_SCHEMA_VERSION = 1
AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
AGENT_RUN_BINDING_SCHEMA_VERSION = 1
AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_REQUEST_SCHEMA_VERSION = 1
AGENT_RUN_PROVIDER_RESULT_SCHEMA_VERSION = 1
AGENT_RUN_RESPONSE_SCHEMA_VERSION = 1
AGENT_RUN_JOB_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION = 2
AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION = 1
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION = 2
AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION = 1
AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION = 2
AGENT_RUN_INITIATOR_SCHEMA_VERSION = 1

AGENT_RUN_JOB_TYPE = "agent.run.v1"
AGENT_RUN_MOVE_TYPE = "agent.run.model_inference.v1"
AGENT_RUN_AGENT_PROVIDER_ROLE = "agent.run.agent_provider"
AGENT_RUN_MODEL_PROVIDER_ROLE = "agent.run.model_provider"
AGENT_RUN_EVENT_SOURCE = "kernel.agent.runtime"
AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE = "kernel.agent.move.model_inference.intent_recorded"
AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE = "kernel.agent.run.failure_closed"
AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE = "core.move.attempted_model_inference"
AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION = 1

# Source-catalog and generic-boundary integrations use these contract identity names.
AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE = AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE = AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE = AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE

AGENT_RUN_INVOKE_COMMAND = "kernel.agent_runs.invoke"
AGENT_RUN_AUTHORITY_GRANT_COMMAND = "kernel.agent_runs.authority.grant"
AGENT_RUN_AUTHORITY_REVOKE_COMMAND = "kernel.agent_runs.authority.revoke"
AGENT_RUN_ALLOWED_COMMAND_ORIGIN = "local.cli"
AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN = "local.http"

AGENT_RUN_PLUGIN_INITIATOR_KIND = "plugin"
AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND = "local_operator"
AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE = "scoped_grant"
AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE = "direct_command"
AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"

AGENT_RUN_RISK_CLASS = "high"
AGENT_RUN_AGENT_PROVIDER_CLASS = "in_process_strategy"
AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS = "none"
AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS = 1
AGENT_RUN_LIFECYCLE_INVALID_REASON = "agent_lifecycle_invalid"
AGENT_RUN_OUTCOME_UNKNOWN = "outcome_unknown"
AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON = "agent_handler_outcome_invalid"

AGENT_RUN_FAILURE_REASON_PRECEDENCE = (
    "bound_model_cardinality_violated",
    "bound_model_not_attempted",
    "bound_model_authority_denied",
    "bound_model_request_invalid",
    "bound_model_unavailable",
    "bound_model_provenance_invalid",
    "bound_model_response_invalid",
    "bound_model_failed",
    "agent_authority_denied",
    "agent_provider_failed",
    "agent_provider_result_invalid",
    "agent_terminal_provenance_failed",
    "agent_terminalization_failed",
)
AGENT_RUN_FAILURE_REASON_CODES = frozenset(AGENT_RUN_FAILURE_REASON_PRECEDENCE)
AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES = frozenset(
    {
        "succeeded",
        "authority_denied",
        "request_invalid",
        "unavailable",
        "provenance_invalid",
        "response_invalid",
        "failed",
        AGENT_RUN_OUTCOME_UNKNOWN,
    }
)

AGENT_RUN_REQUEST_FIELDS = frozenset(("schema_version", "goal", "metadata"))
AGENT_RUN_CONTEXTUAL_REQUEST_FIELDS = frozenset(
    ("schema_version", "goal", "attachments", "metadata")
)
AGENT_RUN_PROVIDER_RESULT_FIELDS = frozenset(("schema_version", "output"))
AGENT_RUN_RESPONSE_FIELDS = frozenset(("schema_version", "job_id", "run_id", "move_id", "output"))
AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider_id",
        "provider_plugin_id",
        "execution_profile",
        "required_model_role",
        "required_capability",
        "accepted_bound_model_callback_attempts",
    )
)
AGENT_RUN_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_provider",
        "selected_model_id",
        "model_authority_scope_digest",
        "runtime_requirement_digest",
    )
)
AGENT_RUN_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "agent_provider",
        "execution_profile",
        "model_authority_scope",
        "binding_digest",
    )
)
AGENT_RUN_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "caller_plugin_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_JOB_METADATA_V2_FIELDS = frozenset(
    (AGENT_RUN_JOB_METADATA_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)
AGENT_RUN_MOVE_METADATA_FIELDS = frozenset(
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
AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "caller_plugin_id",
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
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_FIELDS = frozenset(
    (AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)
AGENT_RUN_FAILURE_CLOSURE_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "caller_plugin_id",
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
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_FAILURE_CLOSURE_V2_FIELDS = frozenset(
    (AGENT_RUN_FAILURE_CLOSURE_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)

AGENT_RUN_INITIATOR_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "kind",
        "actor_id",
        "command_origin",
        "authority_mode",
        "caller_plugin_id",
    )
)

_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_AGENT_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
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
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_AGENT_PROVIDER_AUTHORITY_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "provider_class", "direct_egress_class")
)
_NARROWED_MODEL_REQUEST_FIELDS = frozenset(("schema_version", "input", "generation", "metadata"))
_RELATION_PARTICIPANT_CONTRACT = (
    ("move", RelationTargetType.MOVE),
    ("model_inference_intent_event", RelationTargetType.EVENT),
    ("model_invocation_started_event", RelationTargetType.EVENT),
    ("model_invocation_terminal_event", RelationTargetType.EVENT),
    ("model_inference_trace_event", RelationTargetType.EVENT),
)


class AgentRunContractValidationError(ValueError):
    """Raised when ADR-116 closed contract data is invalid."""


def _validate_agent_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "agent run binding agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_BINDING_FIELDS,
        "agent run binding agent_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_AGENT_PROVIDER_ROLE)
    _required_text("provider_id", provider["provider_id"])
    _required_text("provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "capability_name",
        provider["capability_name"],
        AGENT_RUN_CAPABILITY_NAME,
    )
    _require_fixed_text("risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _required_digest("activated_manifest_digest", provider["activated_manifest_digest"])
    return provider


def _validate_model_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "agent run binding model_provider")
    _require_exact_fields(
        provider,
        _MODEL_PROVIDER_BINDING_FIELDS,
        "agent run binding model_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_MODEL_PROVIDER_ROLE)
    _required_text("provider_id", provider["provider_id"])
    _required_text("provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "capability_name",
        provider["capability_name"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    _require_fixed_text("risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _required_digest("activated_manifest_digest", provider["activated_manifest_digest"])
    _required_text("provider_class", provider["provider_class"])
    _required_text("data_egress_class", provider["data_egress_class"])
    connection_type_id = provider["connection_type_id"]
    if connection_type_id is not None:
        _required_text("connection_type_id", connection_type_id)
    return provider


def _closed_durable_payload(
    payload: Any,
    expected_fields: frozenset[str],
    field_name: str,
    *,
    schema_id: str,
    schema_version: int,
) -> dict[str, Any]:
    contract_payload = _json_object(payload, field_name)
    _require_exact_fields(contract_payload, expected_fields, field_name)
    _require_fixed_text("schema_id", contract_payload["schema_id"], schema_id)
    _require_schema_version(contract_payload["schema_version"], schema_version, field_name)
    _required_false("payload_persisted", contract_payload["payload_persisted"])
    _required_false(
        "response_data_persisted",
        contract_payload["response_data_persisted"],
    )
    return contract_payload


def _validate_common_profile_and_digest_fields(payload: Mapping[str, Any]) -> None:
    _require_supported_single_move_execution_profile(payload["execution_profile"])
    _required_digest("binding_digest", payload["binding_digest"])


def _require_supported_single_move_execution_profile(value: Any) -> str:
    profile = _required_text("execution_profile", value)
    if profile not in AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES:
        raise AgentRunContractValidationError("execution_profile is unsupported.")
    return profile


def _validate_required_text_fields(payload: Mapping[str, Any], fields: Iterable[str]) -> None:
    for field_name in fields:
        _required_text(field_name, payload[field_name])


def _freeze_durable_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise AgentRunContractValidationError("durable agent run payload is invalid.") from exc
    return freeze_json_like(payload)


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise AgentRunContractValidationError("canonical digest payload is invalid.") from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentRunContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise AgentRunContractValidationError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise AgentRunContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_allowed_fields(
    value: Mapping[str, Any],
    allowed_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) - allowed_fields:
        raise AgentRunContractValidationError(f"{field_name} has unsupported fields.")


def _require_required_fields(
    value: Mapping[str, Any],
    required_fields: frozenset[str],
    field_name: str,
) -> None:
    if required_fields - set(value):
        raise AgentRunContractValidationError(f"{field_name} is missing required fields.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise AgentRunContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise AgentRunContractValidationError(f"{field_name} schema_version is unsupported.")


def _validate_text_blocks(value: Any, field_name: str) -> None:
    if not isinstance(value, list) or not value:
        raise AgentRunContractValidationError(f"{field_name} must be a non-empty array.")
    for block in value:
        if not isinstance(block, Mapping):
            raise AgentRunContractValidationError(f"{field_name} blocks must be objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} block")
        _require_fixed_text("type", block["type"], "text")
        text = block["text"]
        if not isinstance(text, str) or not text:
            raise AgentRunContractValidationError(
                f"{field_name} block text must be a non-empty string."
            )


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise AgentRunContractValidationError(f"{field_name} must be an empty object.")


def _required_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise AgentRunContractValidationError(f"{field_name} must be a string.")
    if not value or value != value.strip():
        raise AgentRunContractValidationError(f"{field_name} must not be empty or padded.")
    return value


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if _required_text(field_name, value) != expected:
        raise AgentRunContractValidationError(f"{field_name} is unsupported.")


def _required_digest(field_name: str, value: Any) -> str:
    try:
        return validate_scope_digest(value)
    except ScopedPermissionValidationError as exc:
        raise AgentRunContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        ) from exc


def _required_bool(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise AgentRunContractValidationError(f"{field_name} must be a boolean.")
    return value


def _required_false(field_name: str, value: Any) -> None:
    if value is not False:
        raise AgentRunContractValidationError(f"{field_name} must be false.")
