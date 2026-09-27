"""Exact saved selections. A binding records evidence; it grants no authority."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.declarations.execution_context import (
    validate_host_service_bindings,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    POLICY_CHOICES,
    RISK_ORDER,
    remote_tool_policy_floor,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_SELECTED_TOOLS,
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.remote.invocation import MCP_TOOL_INVOKE_CONTRACT_DIGEST

SAVED_TOOL_BINDING_SCHEMA_ID = "agent.tool.binding.v1"
EXECUTION_TOOL_BINDING_SCHEMA_ID = "agent.tool.binding.v2"
_EXECUTION_FIELDS = {"execution_context_digest", "host_service_bindings"}
TOOL_BINDING_SET_SCHEMA_ID = "agent.tool.binding_set.v1"
TOOL_REQUEST_COMMITMENT_SCHEMA_ID = "agent.tool.request_commitment.v1"

# These are closed alternatives, including explicit nulls. No grant,
# worker, approval, operation or mutable budget coordinate belongs in this set.
# The additive v2 fields pin service authority fingerprints, never grants.
TOOL_COORDINATE_FIELDS = frozenset(
    {
        "source_class",
        "source_id",
        "remote_source_binding_digest",
        "projection_id",
        "remote_tool_id",
        "remote_client_binding_digest",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "definition_digest",
        "arguments_schema_digest",
        "result_schema_digest",
        "request_projection_digest",
        "response_projection_digest",
        "agent_tool_contract_policy_digest",
        "agent_tool_policy_digest",
    }
)
CONNECTION_COMMITMENT_FIELDS = frozenset(
    {
        "connection_binding_digest",
        "client_registration_selection_digest",
        "authorization_binding_digest",
        "protected_resource_digest",
        "oauth_resource_indicator_digest",
        "resource_endpoint_binding_digest",
        "oauth_protected_resource_compatibility_digest",
        "oauth_protected_resource_network_policy_digest",
        "bearer_response_guard_digest",
        "recipient_confidentiality_acceptance_digest",
    }
)
_REMOTE_FIELDS = frozenset(
    {
        "remote_source_binding_digest",
        "remote_client_binding_digest",
        "remote_endpoint_projection_digest",
        "endpoint_digest",
        "observed_catalog_digest",
        "observed_remote_definition_digest",
        "observed_catalog_revision",
        "remote_client_options_snapshot_id",
        "remote_tool_id",
    }
)
_TYPED_FIELDS = frozenset(
    {
        "projection_id",
        "request_projection_digest",
        "response_projection_digest",
        "agent_tool_contract_policy_digest",
        "steward_activated_manifest_digest",
        "steward_runtime_artifact_revision",
    }
)
_OAUTH_FIELDS = frozenset(
    {
        "client_registration_selection_digest",
        "authorization_binding_digest",
        "protected_resource_digest",
        "oauth_resource_indicator_digest",
        "resource_endpoint_binding_digest",
    }
)
_TYPED_OAUTH_FIELDS = frozenset(
    {
        "oauth_protected_resource_compatibility_digest",
        "oauth_protected_resource_network_policy_digest",
    }
)
_BEARER_FIELDS = frozenset(
    {"bearer_response_guard_digest", "recipient_confidentiality_acceptance_digest"}
)
_FIELDS = (
    TOOL_COORDINATE_FIELDS
    | CONNECTION_COMMITMENT_FIELDS
    | _REMOTE_FIELDS
    | _TYPED_FIELDS
    | {
        "schema_id",
        "schema_version",
        "binding_id",
        "ordinal",
        "authentication_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "public_name",
        "public_description",
        "arguments_schema_canonical_json",
        "result_schema_canonical_json",
        "effective_policy",
        "model_tool_compatibility_digest",
        "model_options_observation_digest",
        "tool_options_snapshot_id",
    }
)
_NULLABLE = (
    _REMOTE_FIELDS
    | _TYPED_FIELDS
    | CONNECTION_COMMITMENT_FIELDS
    | {
        "result_schema_digest",
        "result_schema_canonical_json",
    }
)


def _invalid() -> None:
    raise AgentToolContractValidationError("tool_binding_invalid")


def validate_connection_commitments(
    value: Mapping[str, Any], *, source_class: str, authentication_class: str
) -> None:
    """Validate only the fixed presence matrix; eligibility requires host evidence joins."""
    if source_class not in ("typed_capability", "remote_mcp") or authentication_class not in (
        "none",
        "static_bearer",
        "oauth_bearer",
    ):
        _invalid()
    typed = source_class == "typed_capability"
    oauth = authentication_class == "oauth_bearer"
    bearer = authentication_class != "none"
    if typed and authentication_class == "static_bearer":
        _invalid()
    for fields, present in (
        (_OAUTH_FIELDS, oauth),
        (_TYPED_OAUTH_FIELDS, typed and oauth),
        (_BEARER_FIELDS, bearer),
    ):
        for field in fields:
            if (value[field] is not None) != present:
                _invalid()
            if present:
                require_digest(value[field])
    connection = value["connection_binding_digest"]
    if connection is None:
        if not typed or oauth:
            _invalid()
    else:
        require_digest(connection)


def _validate_policy(value: Any, *, remote: bool) -> None:
    if not isinstance(value, Mapping) or set(value) != set(POLICY_CHOICES) | {"risk_floor"}:
        _invalid()
    if value["risk_floor"] not in RISK_ORDER:
        _invalid()
    for field, choices in POLICY_CHOICES.items():
        if value[field] not in choices:
            _invalid()
    if remote:
        floor = remote_tool_policy_floor("mcp.tool.invoke")
        if any(value[key] != expected for key, expected in floor.items() if key != "retry_class"):
            _invalid()
        if value["retry_class"] not in ("none", "pre_dispatch_only"):
            _invalid()
    elif value["operation_approval_class"] == "none" or (
        value["operation_approval_class"] == "run_delegated"
        and value["effect_floor"] != "read_only"
    ):
        _invalid()


def _definition_payload(value: Mapping[str, Any]) -> dict[str, Any]:
    """Project current saved fields; the receiving definition boundary validates them."""
    return {
        "tool_alias": f"tool_{value['ordinal']:04d}",
        **{
            key: value[key]
            for key in (
                "public_name",
                "public_description",
                "arguments_schema_digest",
                "arguments_schema_canonical_json",
                "definition_digest",
            )
        },
    }


@dataclass(frozen=True, slots=True, repr=False)
class SavedToolBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload)
        if not isinstance(value, Mapping):
            _invalid()
        execution = value.get("schema_id") == EXECUTION_TOOL_BINDING_SCHEMA_ID
        if set(value) != _FIELDS | (_EXECUTION_FIELDS if execution else set()):
            _invalid()
        if (
            value["schema_id"]
            != (EXECUTION_TOOL_BINDING_SCHEMA_ID if execution else SAVED_TOOL_BINDING_SCHEMA_ID)
            or type(value["schema_version"]) is not int
            or value["schema_version"] != (2 if execution else 1)
        ):
            _invalid()
        if execution:
            require_digest(value["execution_context_digest"])
            validate_host_service_bindings(value["host_service_bindings"])
            if (
                value["source_class"] != "typed_capability"
                or value["authentication_class"] != "none"
            ):
                _invalid()
        if type(value["ordinal"]) is not int or not 1 <= value["ordinal"] <= MAX_SELECTED_TOOLS:
            _invalid()
        for key in ("binding_id", "tool_options_snapshot_id"):
            require_correlation_id(value[key])
        for key in _FIELDS:
            item = value[key]
            if item is None:
                if key not in _NULLABLE:
                    _invalid()
            elif key.endswith("digest") or key.endswith("artifact_revision"):
                require_digest(item)
        for key in (
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "contract_steward_plugin_id",
            "contract_id",
        ):
            require_identifier(value[key], versioned=key == "contract_id")
        if not value["contract_id"].startswith(value["capability_name"] + "."):
            _invalid()
        source_id = bounded_text(value["source_id"], 255, minimum=1)
        if source_id != source_id.strip():
            _invalid()
        remote = value["source_class"] == "remote_mcp"
        validate_connection_commitments(
            value,
            source_class=value["source_class"],
            authentication_class=value["authentication_class"],
        )
        for fields, present in ((_REMOTE_FIELDS, remote), (_TYPED_FIELDS, not remote)):
            if any((value[field] is not None) != present for field in fields):
                _invalid()
        if remote:
            bounded_text(value["remote_tool_id"], 255, minimum=1)
            require_correlation_id(value["remote_client_options_snapshot_id"])
            if (
                type(value["observed_catalog_revision"]) is not int
                or value["observed_catalog_revision"] < 1
            ):
                _invalid()
            if (
                value["capability_name"],
                value["contract_steward_plugin_id"],
                value["contract_id"],
                value["contract_digest"],
            ) != (
                "mcp.tool.invoke",
                "ai.branespace.core.tools",
                "mcp.tool.invoke.v1",
                MCP_TOOL_INVOKE_CONTRACT_DIGEST,
            ):
                _invalid()
        else:
            require_identifier(value["projection_id"])
        _validate_policy(value["effective_policy"], remote=remote)
        definition = AgentToolDefinition(_definition_payload(value))
        if (value["result_schema_digest"] is None) != (
            value["result_schema_canonical_json"] is None
        ):
            _invalid()
        if not remote and value["result_schema_digest"] is None:
            _invalid()
        if value["result_schema_digest"] is not None:
            schema = AgentToolArgumentsSchema.from_canonical_json(
                value["result_schema_canonical_json"]
            )
            if value["result_schema_digest"] != tool_value_digest(
                "agent.tool.result_schema.v1", schema.schema
            ):
                _invalid()
        if remote:
            observed = {
                "remote_tool_id": value["remote_tool_id"],
                **{
                    key: definition.payload[key]
                    for key in (
                        "public_name",
                        "public_description",
                        "arguments_schema_digest",
                        "arguments_schema_canonical_json",
                    )
                },
            }
            if value["observed_remote_definition_digest"] != tool_value_digest(
                "agent.tool.remote_definition.v1", observed
            ):
                _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(self.payload["schema_id"], self.payload)

    @property
    def definition(self) -> AgentToolDefinition:
        return AgentToolDefinition(_definition_payload(self.payload))

    def request_commitment(self, arguments: Any) -> str:
        schema = AgentToolArgumentsSchema.from_canonical_json(
            self.payload["arguments_schema_canonical_json"]
        )
        validated = schema.validate_arguments(arguments)
        return tool_value_digest(
            TOOL_REQUEST_COMMITMENT_SCHEMA_ID,
            {
                "tool_binding_digest": self.digest,
                "definition_digest": self.payload["definition_digest"],
                "arguments_schema_digest": schema.digest,
                "arguments_canonical_json": canonical_json_bytes(validated).decode("utf-8"),
            },
        )


@dataclass(frozen=True, slots=True, repr=False)
class SavedToolBindingSet:
    bindings: tuple[SavedToolBinding, ...]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.bindings, Sequence)
            or isinstance(self.bindings, str | bytes)
            or len(self.bindings) > MAX_SELECTED_TOOLS
        ):
            _invalid()
        bindings = tuple(self.bindings)
        if any(type(item) is not SavedToolBinding for item in bindings):
            _invalid()
        if [item.payload["ordinal"] for item in bindings] != list(range(1, len(bindings) + 1)):
            _invalid()
        identities = {
            (
                item.payload["source_class"],
                item.payload["source_id"],
                item.payload["projection_id"],
                item.payload["remote_tool_id"],
            )
            for item in bindings
        }
        if len(identities) != len(bindings) or len(
            {item.payload["binding_id"] for item in bindings}
        ) != len(bindings):
            _invalid()
        # All selections belong to one Core-issued aggregate observation and
        # exact model observation; a client cannot merge independent snapshots.
        for key in (
            "tool_options_snapshot_id",
            "model_tool_compatibility_digest",
            "model_options_observation_digest",
        ):
            if len({item.payload[key] for item in bindings}) > 1:
                _invalid()
        bounded_json_value([item.payload for item in bindings], maximum_bytes=2_097_152)
        object.__setattr__(self, "bindings", bindings)

    @property
    def digest(self) -> str:
        return tool_value_digest(
            TOOL_BINDING_SET_SCHEMA_ID, [item.payload for item in self.bindings]
        )
