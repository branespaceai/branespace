"""Content-free binding and lifecycle metadata for sequential agent sessions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    validate_agent_run_initiator_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID,
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    COMPUTER_POSIX_CONTRACT_DIGEST,
    COMPUTER_POSIX_CONTRACT_ID,
    COMPUTER_WINDOWS_CONTRACT_DIGEST,
    COMPUTER_WINDOWS_CONTRACT_ID,
    CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
    CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
    agent_run_sequential_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.sessions import history_contracts
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicySnapshot,
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
    FunctionToolContextEgressAuthorityScope,
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)

SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID = "agent.run.sequential.binding.v1"
SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL = "agent.run.sequential.binding_digest.v1"
SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID = "agent.run.sequential.job_metadata.v1"
SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.sequential.authority_scope.v1"
REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.remote_channel.authority_scope.v1"
REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID = "agent.run.remote_channel.job_metadata.v1"
SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_DIGEST_PROTOCOL = (
    "agent.run.sequential.authority_scope_digest.v1"
)
SEQUENTIAL_AGENT_RUN_JOB_TYPE = "agent.run.v1"
SEQUENTIAL_AGENT_RUN_CAPABILITY_NAME = "agent.run"
SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID = "computer.execute.binding.trusted_host.run_delegated.v1"
SEQUENTIAL_COMPUTER_BINDING_DIGEST_PROTOCOL = "computer.execute.binding_digest.run_delegated.v1"
SEQUENTIAL_COMPUTER_EXECUTION_PROFILE = "computer.execute.run_delegated.agent_sequential.v1"
SEQUENTIAL_COMPUTER_CAPABILITY_NAME = "computer.execute"
SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID = "computer.output_to_agent_bound_model_and_local_operator.v1"

_BINDING_FIELDS = frozenset(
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
_V2_BINDING_FIELDS = _BINDING_FIELDS | _TOOL_BINDING_FIELDS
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
_AUTHORITY_SCOPE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "initiator",
        "execution_profile",
        "binding_digest",
        "plan_commitment",
        "computer_output_flow_id",
        "authority_mode",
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
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"hmac-sha256:[0-9a-f]{64}", re.ASCII)
_MAX_TEXT_UTF8_BYTES = 255


class SequentialAgentSessionMetadataValidationError(ValueError):
    """Raised when content-free sequential session metadata is not exact."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentRunBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_sequential_agent_run_binding(self.payload))

    @property
    def digest(self) -> str:
        return sequential_agent_run_binding_digest(self)

    @property
    def computer_binding(self) -> Mapping[str, Any]:
        return self.payload["computer_binding"]

    @property
    def computer_binding_digest(self) -> str:
        return sequential_computer_binding_digest(self.computer_binding)

    @property
    def image_generation_binding(self) -> SequentialNativeToolBinding | None:
        payload = self.payload.get("image_generation_binding")
        return None if payload is None else SequentialNativeToolBinding(payload)

    @property
    def web_search_binding(self) -> SequentialNativeToolBinding | None:
        payload = self.payload.get("web_search_binding")
        return None if payload is None else SequentialNativeToolBinding(payload)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentRunAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_agent_run_authority_scope(self.payload),
        )

    @property
    def digest(self) -> str:
        return sequential_agent_run_authority_scope_digest(self)


def validate_sequential_agent_run_binding(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "sequential agent binding")
    profile = exact.get("execution_profile")
    function_tools = profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    tool_profile = (
        profile
        in {
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        }
        or function_tools
    )
    binding_fields = _V2_BINDING_FIELDS if tool_profile else _BINDING_FIELDS
    if function_tools:
        binding_fields |= _FUNCTION_TOOL_BINDING_FIELDS
    _require_exact_fields(exact, binding_fields, "sequential agent binding")
    _require_literal(
        "schema_id",
        exact["schema_id"],
        "agent.run.sequential.binding.v2"
        if function_tools
        else SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
    )
    if profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
        raise SequentialAgentSessionMetadataValidationError("execution_profile is unsupported.")
    contextual = agent_run_sequential_execution_profile_is_contextual(profile)
    agent_contract_digest = agent_run_sequential_contract_digest(profile)
    model_contract_id = (
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID if contextual else MODEL_INFER_CONTRACT_ID
    )
    model_contract_digest = (
        MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST if contextual else MODEL_INFER_CONTRACT_DIGEST
    )
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=exact["agent_provider_id"],
        provider_plugin_id=exact["agent_provider_plugin_id"],
        execution_profile=profile,
    )
    if function_tools:
        model_contract_id = requirement.payload["model_contract_id"]
        model_contract_digest = requirement.payload["model_contract_digest"]
    _require_literal(
        "capability_name", exact["capability_name"], SEQUENTIAL_AGENT_RUN_CAPABILITY_NAME
    )
    if function_tools:
        if type(exact["schema_version"]) is not int or exact["schema_version"] != 2:
            raise SequentialAgentSessionMetadataValidationError("binding version is invalid.")
    else:
        _require_version(exact["schema_version"])
    _require_uuid("host_generation_id", exact["host_generation_id"])
    for field_name in (
        binding_fields
        - _BINDING_DIGEST_FIELDS
        - {
            "schema_id",
            "schema_version",
            "execution_profile",
            "capability_name",
            "agent_settings_revision",
            "memory_mode",
            *_MEMORY_FIELDS,
            "computer_binding",
            "computer_output_flow_id",
            *_TOOL_BINDING_FIELDS,
            *_FUNCTION_TOOL_BINDING_FIELDS,
        }
    ):
        _require_text(field_name, exact[field_name])
    for field_name in _BINDING_DIGEST_FIELDS:
        _require_sha256(field_name, exact[field_name])
    _require_literal(
        "agent_worker_handler_facet_id",
        exact["agent_worker_handler_facet_id"],
        AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID
        if function_tools
        else AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    )
    _require_contract_identity(
        payload=exact,
        prefix="agent_contract",
        steward=AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=profile,
        digest=agent_contract_digest,
    )
    _require_contract_identity(
        payload=exact,
        prefix="agent_runtime_sidecar",
        steward=AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=profile,
        digest=agent_contract_digest,
    )
    _require_contract_identity(
        payload=exact,
        prefix="model_contract",
        steward=CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=model_contract_id,
        digest=model_contract_digest,
    )
    _require_contract_identity(
        payload=exact,
        prefix="model_runtime_sidecar",
        steward=CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=model_contract_id,
        digest=model_contract_digest,
    )
    expected_model_scope = "model.infer.authority_scope.v1"
    if function_tools:
        expected_model_scope = (
            UNIFIED_MODEL_TOOLS_SCOPE_ID
            if profile == UNIFIED_FUNCTION_TOOLS_PROFILE
            else INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID
            if profile == INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
            else OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID
            if profile == OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
            else (CONTEXTUAL_MODEL_TOOLS_SCOPE_ID if contextual else MODEL_TOOLS_SCOPE_ID)
        )
        try:
            bindings = SavedToolBindingSet(
                tuple(SavedToolBinding(item) for item in exact["function_tool_bindings"])
            )
            scope = ModelToolsAuthorityScope(
                expected_model_scope, exact["model_tools_authority_scope"]
            )
            scope.require_binding_set(bindings)
        except (ValueError, TypeError) as exc:
            raise SequentialAgentSessionMetadataValidationError(
                "function tool binding is invalid."
            ) from exc
        if (
            bindings.digest != exact["function_tool_binding_set_digest"]
            or scope.digest != exact["model_authority_scope_digest"]
            or any(
                scope.payload[group][field] != exact[binding_field]
                for group, field, binding_field in (
                    ("provider", "provider_id", "model_provider_id"),
                    ("provider", "provider_plugin_id", "model_provider_plugin_id"),
                    ("model", "model_id", "model_id"),
                )
            )
        ):
            raise SequentialAgentSessionMetadataValidationError(
                "function tool model scope is inconsistent."
            )
    _require_literal(
        "model_authority_scope_schema_id",
        exact["model_authority_scope_schema_id"],
        expected_model_scope,
    )
    settings_revision = exact["agent_settings_revision"]
    if settings_revision is not None:
        _require_text("agent_settings_revision", settings_revision)
    if exact["agent_provider_plugin_id"] == exact["model_provider_plugin_id"]:
        raise SequentialAgentSessionMetadataValidationError(
            "agent and model providers must be owned by different plugins."
        )
    mode = exact["memory_mode"]
    if mode == "disabled":
        if any(exact[field_name] is not None for field_name in _MEMORY_FIELDS):
            raise SequentialAgentSessionMetadataValidationError(
                "disabled Memory binding fields must all be null."
            )
    elif mode == "bound":
        for field_name in _MEMORY_FIELDS:
            value = exact[field_name]
            if field_name.endswith("_digest"):
                _require_sha256(field_name, value)
            else:
                _require_text(field_name, value)
        for field_name, expected in (
            ("memory_recipient_id", "agent.memory_recipient.sequential_agent.v1"),
            (
                "memory_downstream_flow_id",
                "agent.memory_downstream_flow.sequential_bound_model.v1",
            ),
            ("memory_policy_id", "agent.memory_policy.persistence_admitted.v1"),
            ("memory_limits_id", "agent.memory_limits.bounded.v1"),
            ("memory_recall_dependency_id", "agent.memory_dependency.recall.v1"),
            ("memory_observe_dependency_id", "agent.memory_dependency.observe.v1"),
        ):
            _require_literal(field_name, exact[field_name], expected)
    else:
        raise SequentialAgentSessionMetadataValidationError("memory_mode is unsupported.")
    if tool_profile:
        for field_name, capability_name in (
            ("image_generation_binding", "image.generate"),
            ("web_search_binding", "web.search"),
        ):
            value = exact[field_name]
            if value is None:
                continue
            try:
                tool_binding = SequentialNativeToolBinding(value)
            except ValueError as exc:
                raise SequentialAgentSessionMetadataValidationError(
                    f"{field_name} is invalid."
                ) from exc
            if tool_binding.payload["capability_name"] != capability_name:
                raise SequentialAgentSessionMetadataValidationError(
                    f"{field_name} capability is invalid."
                )
    computer = validate_sequential_computer_binding(exact["computer_binding"])
    if computer["host_generation_id"] != exact["host_generation_id"]:
        raise SequentialAgentSessionMetadataValidationError(
            "agent and computer binding generations differ."
        )
    _require_literal(
        "computer_output_flow_id",
        exact["computer_output_flow_id"],
        SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    )
    expected_requirement_digest = requirement.digest
    if exact["runtime_requirement_digest"] != expected_requirement_digest:
        raise SequentialAgentSessionMetadataValidationError(
            "runtime_requirement_digest does not match the host-fixed requirement."
        )
    return freeze_json_like(exact)


def sequential_agent_run_binding_digest(
    binding: SequentialAgentRunBinding | Mapping[str, Any],
) -> str:
    payload = binding.payload if isinstance(binding, SequentialAgentRunBinding) else binding
    exact = validate_sequential_agent_run_binding(payload)
    return _domain_separated_digest(
        protocol=(
            "agent.run.sequential.binding_digest.v2"
            if exact["schema_version"] == 2
            else SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL
        ),
        field_name="binding",
        payload=exact,
    )


def validate_sequential_computer_binding(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "sequential computer binding")
    _require_exact_fields(exact, _COMPUTER_BINDING_FIELDS, "sequential computer binding")
    _require_literal("schema_id", exact["schema_id"], SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID)
    _require_version(exact["schema_version"])
    _require_literal("profile_id", exact["profile_id"], SEQUENTIAL_COMPUTER_EXECUTION_PROFILE)
    _require_literal(
        "capability_name", exact["capability_name"], SEQUENTIAL_COMPUTER_CAPABILITY_NAME
    )
    _require_uuid("host_generation_id", exact["host_generation_id"])
    _require_uuid("resource_reference", exact["resource_reference"])
    for field_name in (
        _COMPUTER_BINDING_FIELDS
        - _COMPUTER_DIGEST_FIELDS
        - {
            "schema_id",
            "schema_version",
            "profile_id",
            "capability_name",
            "platform_family",
            "principal_class",
            "trust_class",
            "containment",
        }
    ):
        _require_text(field_name, exact[field_name])
    for field_name in _COMPUTER_DIGEST_FIELDS:
        _require_sha256(field_name, exact[field_name])
    if exact["platform_family"] not in {"posix", "windows"}:
        raise SequentialAgentSessionMetadataValidationError(
            "computer platform_family is unsupported."
        )
    _require_literal("principal_class", exact["principal_class"], "current_user")
    _require_literal("trust_class", exact["trust_class"], "trusted_host")
    _require_literal("containment", exact["containment"], "none")
    if exact["platform_family"] == "posix":
        contract_id = COMPUTER_POSIX_CONTRACT_ID
        contract_digest = COMPUTER_POSIX_CONTRACT_DIGEST
    else:
        contract_id = COMPUTER_WINDOWS_CONTRACT_ID
        contract_digest = COMPUTER_WINDOWS_CONTRACT_DIGEST
    _require_contract_identity(
        payload=exact,
        prefix="contract",
        steward=CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        digest=contract_digest,
    )
    _require_contract_identity(
        payload=exact,
        prefix="runtime_sidecar",
        steward=CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        digest=contract_digest,
    )
    return freeze_json_like(exact)


def sequential_computer_binding_digest(binding: Mapping[str, Any]) -> str:
    exact = validate_sequential_computer_binding(binding)
    return _domain_separated_digest(
        protocol=SEQUENTIAL_COMPUTER_BINDING_DIGEST_PROTOCOL,
        field_name="binding",
        payload=exact,
    )


def sequential_function_tool_context_egress_scope(
    binding: SequentialAgentRunBinding,
) -> FunctionToolContextEgressAuthorityScope:
    """Derive v3 disclosure authority from exact v2 binding and host selection contracts."""
    if type(binding) is not SequentialAgentRunBinding or binding.payload["schema_version"] != 2:
        raise SequentialAgentSessionMetadataValidationError("function-tool binding is not exact.")
    value = binding.payload
    return FunctionToolContextEgressAuthorityScope(
        {
            "schema_version": 3,
            "execution_profile": value["execution_profile"],
            "agent_provider": {
                "provider_id": value["agent_provider_id"],
                "provider_plugin_id": value["agent_provider_plugin_id"],
            },
            "model_tools_authority_scope": {
                "schema_id": value["model_authority_scope_schema_id"],
                "canonical_scope": value["model_tools_authority_scope"],
                "digest": value["model_authority_scope_digest"],
            },
            "agent_run_binding_v2_digest": binding.digest,
            "saved_profile_tool_binding_set_digest": value["function_tool_binding_set_digest"],
            "history_disclosure": {"class": "completed_conversation_text_and_selected_artifacts"},
            "selection_contract": {
                "schema_id": AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            },
            "artifact_selection_contract": {
                "schema_id": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
            },
        }
    )


def sequential_function_tool_context_egress_scope_v4(
    binding: SequentialAgentRunBinding,
) -> FunctionToolContextEgressAuthorityScope:
    """Derive current disclosure intent without changing the exact Run binding."""
    # The historical derivation validates the complete closed v2 binding first.
    scope = dict(sequential_function_tool_context_egress_scope(binding).payload)
    disclosure_binding = to_json_compatible(binding.payload)
    del disclosure_binding["host_generation_id"]
    del disclosure_binding["computer_binding"]["host_generation_id"]
    del disclosure_binding["computer_binding"]["resource_reference"]
    del scope["agent_run_binding_v2_digest"]
    scope["schema_version"] = 4
    scope["history_disclosure"] = {"class": history_contracts.CONVERSATION_HISTORY_DISCLOSURE_CLASS}
    scope["selection_contract"] = {
        "schema_id": history_contracts.AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
        "digest": history_contracts.AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    }
    scope["agent_run_disclosure_binding_v1_digest"] = _domain_separated_digest(
        protocol="agent.run.function_tool_disclosure_binding.v1",
        field_name="binding",
        payload=disclosure_binding,
    )
    return FunctionToolContextEgressAuthorityScope(scope)


def sequential_agent_run_authority_scope(
    *,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    plan_commitment: str,
) -> SequentialAgentRunAuthorityScope:
    if not isinstance(initiator, AgentRunInitiator) or initiator.kind not in (
        "local_operator",
        "remote_channel",
    ):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential authority requires a local operator initiator."
        )
    if not isinstance(binding, SequentialAgentRunBinding):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential authority binding is not exact."
        )
    remote = initiator.kind == "remote_channel"
    if (
        remote
        and initiator.payload["remote_channel"]["host_generation"]
        != binding.payload["host_generation_id"]
    ):
        raise SequentialAgentSessionMetadataValidationError("remote host generation differs.")
    return SequentialAgentRunAuthorityScope(
        {
            "schema_id": REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID
            if remote
            else SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "schema_version": 1,
            "initiator": initiator.payload,
            "execution_profile": binding.payload["execution_profile"],
            "binding_digest": binding.digest,
            "plan_commitment": plan_commitment,
            "computer_output_flow_id": SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
            "authority_mode": "paired_channel" if remote else "direct_command",
        }
    )


def validate_sequential_agent_run_authority_scope(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "sequential agent authority scope")
    remote = exact.get("schema_id") == REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID
    _require_exact_fields(
        exact,
        _AUTHORITY_SCOPE_FIELDS,
        "sequential agent authority scope",
    )
    _require_literal(
        "schema_id",
        exact["schema_id"],
        REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID
        if remote
        else SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_version(exact["schema_version"])
    initiator = validate_agent_run_initiator_payload(exact["initiator"])
    if initiator["kind"] != ("remote_channel" if remote else "local_operator"):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent authority initiator must be local operator."
        )
    if exact["execution_profile"] not in (
        AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise SequentialAgentSessionMetadataValidationError("execution_profile is unsupported.")
    _require_sha256("binding_digest", exact["binding_digest"])
    _require_hmac_sha256("plan_commitment", exact["plan_commitment"])
    _require_literal(
        "computer_output_flow_id",
        exact["computer_output_flow_id"],
        SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    )
    _require_literal(
        "authority_mode",
        exact["authority_mode"],
        "paired_channel" if remote else "direct_command",
    )
    return freeze_json_like(exact)


def sequential_agent_run_authority_scope_digest(
    scope: SequentialAgentRunAuthorityScope | Mapping[str, Any],
) -> str:
    payload = scope.payload if isinstance(scope, SequentialAgentRunAuthorityScope) else scope
    exact = validate_sequential_agent_run_authority_scope(payload)
    return _domain_separated_digest(
        protocol=SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_DIGEST_PROTOCOL,
        field_name="authority_scope",
        payload=exact,
    )


def sequential_agent_run_job_metadata(
    *,
    invocation_id: str,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation_id: str,
    delegation_scope_digest: str,
    plan_commitment: str,
    agent_run_policy: AgentRunPolicySnapshot | None = None,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise SequentialAgentSessionMetadataValidationError("initiator is not exact.")
    if initiator.kind not in ("local_operator", "remote_channel"):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent session requires a local operator initiator."
        )
    if not isinstance(authority_scope, SequentialAgentRunAuthorityScope):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent authority scope is not exact."
        )
    if (
        authority_scope.payload["initiator"] != initiator.payload
        or authority_scope.payload["execution_profile"] != binding.payload["execution_profile"]
        or authority_scope.payload["binding_digest"] != binding.digest
        or authority_scope.payload["plan_commitment"] != plan_commitment
    ):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent authority scope lineage is inconsistent."
        )
    payload = {
        "schema_id": REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID
        if initiator.kind == "remote_channel"
        else SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
        "schema_version": 1,
        "invocation_id": invocation_id,
        "initiator": initiator.payload,
        "agent_provider_id": binding.payload["agent_provider_id"],
        "agent_provider_plugin_id": binding.payload["agent_provider_plugin_id"],
        "execution_profile": binding.payload["execution_profile"],
        "binding": binding.payload,
        "binding_digest": binding.digest,
        "authority_scope_schema_id": authority_scope.payload["schema_id"],
        "authority_scope_digest": authority_scope.digest,
        "delegation_id": delegation_id,
        "delegation_scope_digest": delegation_scope_digest,
        "plan_commitment": plan_commitment,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if agent_run_policy is not None:
        if type(agent_run_policy) is not AgentRunPolicySnapshot:
            raise SequentialAgentSessionMetadataValidationError("agent_run_policy is invalid.")
        payload["agent_run_policy"] = agent_run_policy.value()
    return validate_sequential_agent_run_job_metadata(payload)


def validate_sequential_agent_run_job_metadata(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "sequential agent Job metadata")
    remote = exact.get("schema_id") == REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID
    fields = _JOB_METADATA_FIELDS | ({"agent_run_policy"} if "agent_run_policy" in exact else set())
    _require_exact_fields(exact, fields, "sequential agent Job metadata")
    if "agent_run_policy" in exact:
        try:
            agent_run_policy_snapshot_from_value(exact["agent_run_policy"])
        except ValueError as exc:
            raise SequentialAgentSessionMetadataValidationError(
                "agent_run_policy is invalid."
            ) from exc
        if exact["execution_profile"] not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            raise SequentialAgentSessionMetadataValidationError(
                "agent_run_policy profile is invalid."
            )
    _require_literal(
        "schema_id",
        exact["schema_id"],
        REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID
        if remote
        else SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    )
    _require_version(exact["schema_version"])
    for field_name in ("agent_provider_id", "agent_provider_plugin_id"):
        _require_text(field_name, exact[field_name])
    _require_uuid("invocation_id", exact["invocation_id"])
    _require_uuid("delegation_id", exact["delegation_id"])
    if exact["execution_profile"] not in (
        AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise SequentialAgentSessionMetadataValidationError("execution_profile is unsupported.")
    _require_literal(
        "authority_scope_schema_id",
        exact["authority_scope_schema_id"],
        REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID
        if remote
        else SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    initiator = validate_agent_run_initiator_payload(exact["initiator"])
    if initiator["kind"] != ("remote_channel" if remote else "local_operator"):
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent Job initiator must be local operator."
        )
    # The digest validates this private JSON snapshot; constructing a binding
    # first would validate the same captured value twice.
    binding = exact["binding"]
    if not isinstance(binding, Mapping):
        raise SequentialAgentSessionMetadataValidationError("binding must be an object.")
    if remote and initiator["remote_channel"]["host_generation"] != binding.get(
        "host_generation_id"
    ):
        raise SequentialAgentSessionMetadataValidationError("remote host generation differs.")
    if exact["binding_digest"] != sequential_agent_run_binding_digest(binding):
        raise SequentialAgentSessionMetadataValidationError(
            "binding_digest does not match the Job binding."
        )
    if (
        exact["agent_provider_id"] != binding["agent_provider_id"]
        or exact["agent_provider_plugin_id"] != binding["agent_provider_plugin_id"]
        or exact["execution_profile"] != binding["execution_profile"]
    ):
        raise SequentialAgentSessionMetadataValidationError(
            "Job agent provider does not match its binding."
        )
    for field_name in (
        "binding_digest",
        "authority_scope_digest",
        "delegation_scope_digest",
    ):
        _require_sha256(field_name, exact[field_name])
    _require_hmac_sha256("plan_commitment", exact["plan_commitment"])
    if exact["payload_persisted"] is not False or exact["response_data_persisted"] is not False:
        raise SequentialAgentSessionMetadataValidationError(
            "sequential agent lifecycle cannot persist content."
        )
    return freeze_json_like(exact)


def _domain_separated_digest(*, protocol: str, field_name: str, payload: Mapping[str, Any]) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": protocol,
        field_name: payload,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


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
    if type(value) is not str:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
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
