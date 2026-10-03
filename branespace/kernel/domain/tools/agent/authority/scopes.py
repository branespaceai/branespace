"""Exact additive authority scopes for profile-bound tools; no grant creation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    CONVERSATION_HISTORY_DISCLOSURE_CLASS,
    LEGACY_DISCLOSURE_CLASS,
    LEGACY_SELECTION_SCHEMA_ID,
    valid_history_disclosure,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_ID,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    TOOL_COORDINATE_FIELDS,
    SavedToolBindingSet,
    _definition_payload,
    validate_connection_commitments,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value, bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.remote.catalog import MCP_CATALOG_READ_CONTRACT_DIGEST
from branespace.kernel.domain.tools.remote.invocation import MCP_TOOL_INVOKE_CONTRACT_DIGEST

FUNCTION_TOOLS_PROFILE = "agent.run.sequential.conversation_function_tools_trusted_host.v1"
CONTEXTUAL_FUNCTION_TOOLS_PROFILE = (
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1"
)
OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE = (
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2"
)
INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE = (
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3"
)
UNIFIED_FUNCTION_TOOLS_PROFILE = (
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4"
)
MODEL_TOOLS_SCOPE_ID = "model.infer.tools.authority_scope.v1"
CONTEXTUAL_MODEL_TOOLS_SCOPE_ID = "model.infer.contextual_tools.authority_scope.v1"
OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID = "model.infer.contextual_tools.authority_scope.v2"
INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID = "model.infer.contextual_tools.authority_scope.v3"
UNIFIED_MODEL_TOOLS_SCOPE_ID = "model.infer.contextual_tools.authority_scope.v4"
TOOL_USE_SCOPE_ID = "agent.run.tool_use.authority_scope.v1"
CONTEXT_EGRESS_SCOPE_ID = "agent.run.conversation_context_egress_authority_scope.v3"
STABLE_CONTEXT_EGRESS_SCOPE_ID = "agent.run.conversation_context_egress_authority_scope.v4"
MEMORY_INTENT_CONTEXT_EGRESS_SCOPE_ID = "agent.run.conversation_context_egress_authority_scope.v5"
DEFINITION_DISCLOSURE_CLASS = "untrusted_tool_definitions"
RESULT_DISCLOSURE_CLASS = "untrusted_tool_results"
_MODEL_BASE_FIELDS = frozenset({"schema_version", "provider", "model", "data_egress", "connection"})
_MODEL_CONTEXT_FIELDS = frozenset(
    {
        "model_contract_id",
        "saved_profile_tool_binding_set_digest",
        "tool_definition_set_digest",
        "definition_disclosure_class",
        "result_disclosure_class",
    }
)
_PROFILE_MODEL = {
    FUNCTION_TOOLS_PROFILE: (MODEL_TOOLS_SCOPE_ID, MODEL_INFER_TOOLS_CONTRACT_ID),
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE: (
        CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    ),
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    ),
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    ),
    UNIFIED_FUNCTION_TOOLS_PROFILE: (
        UNIFIED_MODEL_TOOLS_SCOPE_ID,
        MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    ),
}
_AGENT_PROVIDER_FIELDS = frozenset(
    {"provider_id", "provider_plugin_id", "runtime_artifact_revision"}
)
_TOOL_SCOPE_FIELDS = CONNECTION_COMMITMENT_FIELDS | {
    "schema_version",
    "execution_profile",
    "saved_profile_tool_binding_set_digest",
    "saved_profile_tool_binding_digest",
    "agent_provider",
    "tool",
    "flows",
}
_MCP_PROVIDER_FIELDS = frozenset(
    {
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
    }
)
_MCP_BASE_FIELDS = (
    CONNECTION_COMMITMENT_FIELDS
    - {
        "oauth_protected_resource_compatibility_digest",
        "oauth_protected_resource_network_policy_digest",
    }
) | {
    "schema_version",
    "provider",
    "remote_client_binding_digest",
    "remote_source_id",
    "remote_source_binding_digest",
    "endpoint_digest",
    "agent_tool_policy_digest",
    "network_policy_class",
    "data_egress_class",
}
_MCP_INVOKE_FIELDS = frozenset(
    {
        "observed_catalog_digest",
        "remote_tool_id",
        "definition_digest",
        "arguments_schema_digest",
        "result_schema_digest",
        "effect_class",
    }
)


def _invalid() -> None:
    raise AgentToolContractValidationError("tool_authority_scope_invalid")


def _object(value: Any, fields: frozenset[str] | set[str]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        _invalid()
    return value


def _version(value: Mapping[str, Any], version: int = 1) -> None:
    if type(value["schema_version"]) is not int or value["schema_version"] != version:
        _invalid()


def _profile(value: Any) -> tuple[str, str]:
    require_identifier(value, versioned=True)
    if value not in _PROFILE_MODEL:
        _invalid()
    return _PROFILE_MODEL[value]


def function_tool_profile_accepts_artifacts(execution_profile: str, has_artifacts: bool) -> bool:
    """Check the fixed profile mode without selecting or authorizing a contract."""
    _profile(execution_profile)
    if type(has_artifacts) is not bool:
        _invalid()
    return execution_profile in {
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
    } or has_artifacts == (execution_profile == CONTEXTUAL_FUNCTION_TOOLS_PROFILE)


def _connection(value: Mapping[str, Any], *, source_class: str) -> None:
    authentication = (
        "oauth_bearer"
        if value["authorization_binding_digest"] is not None
        else ("static_bearer" if value["bearer_response_guard_digest"] is not None else "none")
    )
    validate_connection_commitments(
        value, source_class=source_class, authentication_class=authentication
    )


@dataclass(frozen=True, slots=True, repr=False)
class ModelToolsAuthorityScope:
    schema_id: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        expected = dict(_PROFILE_MODEL.values()).get(self.schema_id)
        if expected is None:
            _invalid()
        value = _object(bounded_json_value(self.payload), _MODEL_BASE_FIELDS | {"tool_context"})
        _version(value)
        try:
            ModelInferenceAuthorityScope({key: value[key] for key in _MODEL_BASE_FIELDS})
        except ModelInferenceAuthorityValidationError:
            _invalid()
        for field in ("provider_id", "provider_plugin_id"):
            require_identifier(value["provider"][field])
        bounded_text(value["model"]["model_id"], 255, minimum=1)
        if value["model"]["model_id"] == "*":
            _invalid()
        context = _object(value["tool_context"], _MODEL_CONTEXT_FIELDS)
        if (
            context["model_contract_id"] != expected
            or context["definition_disclosure_class"] != DEFINITION_DISCLOSURE_CLASS
            or context["result_disclosure_class"] != RESULT_DISCLOSURE_CLASS
        ):
            _invalid()
        require_digest(context["saved_profile_tool_binding_set_digest"])
        require_digest(context["tool_definition_set_digest"])
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_binding_set(
        cls,
        *,
        execution_profile: str,
        model: ModelInferenceAuthorityScope,
        bindings: SavedToolBindingSet,
    ) -> ModelToolsAuthorityScope:
        schema_id, contract_id = _profile(execution_profile)
        if (
            type(model) is not ModelInferenceAuthorityScope
            or type(bindings) is not SavedToolBindingSet
        ):
            _invalid()
        binding_set_digest = bindings.digest
        return cls(
            schema_id,
            dict(model.payload)
            | {
                "tool_context": {
                    "model_contract_id": contract_id,
                    "saved_profile_tool_binding_set_digest": binding_set_digest,
                    "tool_definition_set_digest": tool_definition_set_digest(
                        binding_set_digest,
                        [_definition_payload(item.payload) for item in bindings.bindings],
                    ),
                    "definition_disclosure_class": DEFINITION_DISCLOSURE_CLASS,
                    "result_disclosure_class": RESULT_DISCLOSURE_CLASS,
                }
            },
        )

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)

    def require_binding_set(self, bindings: SavedToolBindingSet) -> None:
        if type(bindings) is not SavedToolBindingSet:
            _invalid()
        context = self.payload["tool_context"]
        binding_set_digest = bindings.digest
        if context["saved_profile_tool_binding_set_digest"] != binding_set_digest or context[
            "tool_definition_set_digest"
        ] != tool_definition_set_digest(
            binding_set_digest, [_definition_payload(item.payload) for item in bindings.bindings]
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ToolUseAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = _object(bounded_json_value(self.payload), _TOOL_SCOPE_FIELDS)
        _version(value)
        _profile(value["execution_profile"])
        require_digest(value["saved_profile_tool_binding_set_digest"])
        require_digest(value["saved_profile_tool_binding_digest"])
        provider = _object(value["agent_provider"], _AGENT_PROVIDER_FIELDS)
        require_digest(provider["runtime_artifact_revision"])
        for field in ("provider_id", "provider_plugin_id"):
            require_identifier(provider[field])
        tool = _object(value["tool"], TOOL_COORDINATE_FIELDS)
        remote = tool["source_class"] == "remote_mcp"
        if tool["source_class"] not in ("typed_capability", "remote_mcp"):
            _invalid()
        for field in (
            "projection_id",
            "request_projection_digest",
            "response_projection_digest",
            "agent_tool_contract_policy_digest",
        ):
            if (tool[field] is not None) != (not remote):
                _invalid()
        for field in (
            "remote_tool_id",
            "remote_source_binding_digest",
            "remote_client_binding_digest",
        ):
            if (tool[field] is not None) != remote:
                _invalid()
        for field, item in tool.items():
            if item is None:
                if field not in {
                    "projection_id",
                    "remote_tool_id",
                    "remote_source_binding_digest",
                    "remote_client_binding_digest",
                    "request_projection_digest",
                    "response_projection_digest",
                    "agent_tool_contract_policy_digest",
                    "result_schema_digest",
                }:
                    _invalid()
            elif field.endswith("digest"):
                require_digest(item)
            else:
                bounded_text(item, 255, minimum=1)
        for field in (
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "contract_steward_plugin_id",
            "contract_id",
        ):
            require_identifier(tool[field], versioned=field == "contract_id")
        if not tool["contract_id"].startswith(tool["capability_name"] + "."):
            _invalid()
        if remote and (
            tool["capability_name"],
            tool["contract_steward_plugin_id"],
            tool["contract_id"],
            tool["contract_digest"],
        ) != (
            "mcp.tool.invoke",
            "ai.branespace.core.tools",
            "mcp.tool.invoke.v1",
            MCP_TOOL_INVOKE_CONTRACT_DIGEST,
        ):
            _invalid()
        _connection(value, source_class=tool["source_class"])
        flows = _object(
            value["flows"],
            {"definition_to_model_class", "arguments_to_tool_class", "result_to_model_class"},
        )
        if (
            flows["definition_to_model_class"] != DEFINITION_DISCLOSURE_CLASS
            or flows["result_to_model_class"] != RESULT_DISCLOSURE_CLASS
            or flows["arguments_to_tool_class"] not in MODEL_INFER_DATA_EGRESS_CLASSES
        ):
            _invalid()
        if remote and flows["arguments_to_tool_class"] != "external_provider":
            _invalid()
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_binding_set(
        cls,
        *,
        execution_profile: str,
        agent_provider: Mapping[str, Any],
        bindings: SavedToolBindingSet,
        binding_id: str,
    ) -> ToolUseAuthorityScope:
        if type(bindings) is not SavedToolBindingSet:
            _invalid()
        matches = [item for item in bindings.bindings if item.payload["binding_id"] == binding_id]
        if len(matches) != 1:
            _invalid()
        binding = matches[0]
        return cls(
            {
                "schema_version": 1,
                "execution_profile": execution_profile,
                "saved_profile_tool_binding_set_digest": bindings.digest,
                "saved_profile_tool_binding_digest": binding.digest,
                "agent_provider": agent_provider,
                "tool": {key: binding.payload[key] for key in TOOL_COORDINATE_FIELDS},
                **{key: binding.payload[key] for key in CONNECTION_COMMITMENT_FIELDS},
                "flows": {
                    "definition_to_model_class": DEFINITION_DISCLOSURE_CLASS,
                    "arguments_to_tool_class": binding.payload["effective_policy"][
                        "data_egress_floor"
                    ],
                    "result_to_model_class": RESULT_DISCLOSURE_CLASS,
                },
            }
        )

    @property
    def schema_id(self) -> str:
        return TOOL_USE_SCOPE_ID

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolContextEgressAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        payload = bounded_json_value(self.payload)
        if not isinstance(payload, Mapping):
            _invalid()
        version = payload.get("schema_version")
        if type(version) is not int or version not in {3, 4, 5}:
            _invalid()
        binding_field = (
            "agent_run_binding_v2_digest"
            if version == 3
            else "agent_run_disclosure_binding_v1_digest"
            if version == 4
            else "agent_run_disclosure_binding_v2_digest"
        )
        value = _object(
            payload,
            {
                "schema_version",
                "execution_profile",
                "agent_provider",
                "model_tools_authority_scope",
                binding_field,
                "saved_profile_tool_binding_set_digest",
                "history_disclosure",
                "selection_contract",
                "artifact_selection_contract",
            },
        )
        model_schema_id, _ = _profile(value["execution_profile"])
        provider = _object(value["agent_provider"], {"provider_id", "provider_plugin_id"})
        for item in provider.values():
            require_identifier(item)
        require_digest(value[binding_field])
        root = require_digest(value["saved_profile_tool_binding_set_digest"])
        nested = _object(
            value["model_tools_authority_scope"], {"schema_id", "canonical_scope", "digest"}
        )
        if nested["schema_id"] != model_schema_id:
            _invalid()
        model = ModelToolsAuthorityScope(model_schema_id, nested["canonical_scope"])
        if (
            nested["digest"] != model.digest
            or model.payload["tool_context"]["saved_profile_tool_binding_set_digest"] != root
        ):
            _invalid()
        classification = _object(value["history_disclosure"], {"class"})["class"]
        selection = _object(value["selection_contract"], {"schema_id", "digest"})
        if version == 5:
            if classification != CONVERSATION_HISTORY_DISCLOSURE_CLASS or selection != {
                "schema_id": AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            }:
                _invalid()
        elif (
            classification == LEGACY_DISCLOSURE_CLASS
            and selection["schema_id"] == LEGACY_SELECTION_SCHEMA_ID
        ):
            require_digest(selection["digest"])
        elif version != 4 or not valid_history_disclosure(classification, selection):
            _invalid()
        artifacts = _object(value["artifact_selection_contract"], {"schema_id", "digest"})
        if artifacts["schema_id"] != "conversation.turn.artifact_context_selection.v1":
            _invalid()
        require_digest(artifacts["digest"])
        object.__setattr__(self, "payload", value)

    @property
    def schema_id(self) -> str:
        return (
            CONTEXT_EGRESS_SCOPE_ID
            if self.payload["schema_version"] == 3
            else STABLE_CONTEXT_EGRESS_SCOPE_ID
            if self.payload["schema_version"] == 4
            else MEMORY_INTENT_CONTEXT_EGRESS_SCOPE_ID
        )

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class McpAuthorityScope:
    schema_id: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_id not in (
            "mcp.catalog.read.authority_scope.v1",
            "mcp.tool.invoke.authority_scope.v1",
        ):
            _invalid()
        invoke = self.schema_id == "mcp.tool.invoke.authority_scope.v1"
        value = _object(
            bounded_json_value(self.payload),
            _MCP_BASE_FIELDS | (_MCP_INVOKE_FIELDS if invoke else set()),
        )
        _version(value)
        provider = _object(value["provider"], _MCP_PROVIDER_FIELDS)
        for field, item in provider.items():
            if field.endswith("digest") or field == "runtime_artifact_revision":
                require_digest(item)
            else:
                require_identifier(item, versioned=field == "contract_id")
        expected = (
            ("mcp.tool.invoke.v1", MCP_TOOL_INVOKE_CONTRACT_DIGEST)
            if invoke
            else ("mcp.catalog.read.v1", MCP_CATALOG_READ_CONTRACT_DIGEST)
        )
        if (
            provider["contract_steward_plugin_id"] != "ai.branespace.core.tools"
            or (provider["contract_id"], provider["contract_digest"]) != expected
        ):
            _invalid()
        for field, item in value.items():
            if field.endswith("digest") and item is not None:
                require_digest(item)
        for field in (
            "remote_client_binding_digest",
            "remote_source_binding_digest",
            "endpoint_digest",
            "agent_tool_policy_digest",
        ):
            require_digest(value[field])
        bounded_text(value["remote_source_id"], 255, minimum=1)
        _connection(
            dict(value)
            | {
                "oauth_protected_resource_compatibility_digest": None,
                "oauth_protected_resource_network_policy_digest": None,
            },
            source_class="remote_mcp",
        )
        if (
            value["network_policy_class"] != "remote_mcp_strict"
            or value["data_egress_class"] != "external_provider"
        ):
            _invalid()
        if invoke:
            for field in (
                "observed_catalog_digest",
                "definition_digest",
                "arguments_schema_digest",
            ):
                require_digest(value[field])
            bounded_text(value["remote_tool_id"], 255, minimum=1)
            if value["effect_class"] != "unclassified_external":
                _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)
