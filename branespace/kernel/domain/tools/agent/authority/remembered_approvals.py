"""Explicit consent to future arguments, retaining distinct MCP and typed identities."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_OPERATION_APPROVAL_SCHEMA_ID,
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    tool_timestamp,
)

REMEMBERED_TOOL_APPROVAL_SCHEMA = "agent.tool.remembered_approval.v1"
TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA = "agent.tool.typed_remembered_approval.v1"
REMEMBERED_TOOL_APPROVAL_EVENT = "kernel.agent_tool.remembered_approval.transitioned"
_FIELDS = {
    "schema_id",
    "schema_version",
    "consent_id",
    "revision",
    "state",
    "scope",
    "profile_id",
    "conversation_id",
    "tool_identity_digest",
    "source_approval",
    "issued_at",
    "updated_at",
    "tool_name",
    "source_id",
}
_OBSERVATIONS = {
    "binding_id",
    "ordinal",
    "observed_catalog_digest",
    "observed_catalog_revision",
    "remote_client_options_snapshot_id",
    "tool_options_snapshot_id",
    "model_options_observation_digest",
}


def remembered_tool_identity(binding, model, agent_binding):
    """Keep every authority-bearing coordinate, excluding only selection observations."""
    if binding.payload["source_class"] != "remote_mcp":
        raise AgentToolContractValidationError("remembered_tool_requires_mcp")
    return tool_value_digest(
        "agent.tool.remembered_identity.v1",
        _identity_payload(binding, model, agent_binding),
    )


def typed_remembered_tool_identity(binding, model, agent_binding):
    """Only SDK execution-context bindings can acquire typed conversation consent."""
    TypedToolExecutionAuthorityScope(binding)
    return tool_value_digest(
        "agent.tool.typed_remembered_identity.v1",
        _identity_payload(binding, model, agent_binding),
    )


def _identity_payload(binding, model, agent_binding):
    return {
        "tool": {key: value for key, value in binding.payload.items() if key not in _OBSERVATIONS},
        "model": {
            key: model.payload[key] for key in ("provider", "model", "data_egress", "connection")
        },
        "model_scope_schema_id": model.schema_id,
        "agent": {
            key: agent_binding[key]
            for key in (
                "execution_profile",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "agent_runtime_artifact_revision",
            )
        },
    }


@dataclass(frozen=True, slots=True, repr=False)
class RememberedToolApproval:
    payload: Mapping

    def __post_init__(self):
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            if (
                not isinstance(value, Mapping)
                or set(value) != _FIELDS
                or value["schema_id"]
                not in {REMEMBERED_TOOL_APPROVAL_SCHEMA, TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA}
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["scope"] not in {"conversation", "profile"}
                or value["state"] not in {"active", "revoked"}
                or type(value["revision"]) is not int
                or value["revision"] != (1 if value["state"] == "active" else 2)
                or (value["conversation_id"] is None) != (value["scope"] == "profile")
                or value["schema_id"] == TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA
                and value["scope"] != "conversation"
            ):
                raise ValueError
            require_correlation_id(value["consent_id"])
            validate_preset_id(value["profile_id"])
            if value["conversation_id"] is not None:
                require_correlation_id(value["conversation_id"])
            require_digest(value["tool_identity_digest"])
            bounded_text(value["tool_name"], 1024, minimum=1)
            bounded_text(value["source_id"], 1024, minimum=1)
            source = ToolOperationApproval(value["source_approval"])
            if (
                source.payload["schema_id"] != TOOL_OPERATION_APPROVAL_SCHEMA_ID
                or source.payload["state"] != "approved"
                or (
                    source.payload["source_class"] != "typed_capability"
                    or source.payload["authentication_class"] != "none"
                    or source.payload["leaf_scope_schema_id"]
                    != TypedToolExecutionAuthorityScope.schema_id
                    if value["schema_id"] == TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA
                    else source.payload["source_class"] != "remote_mcp"
                )
                or not (
                    tool_timestamp(source.payload["issued_at"])
                    <= tool_timestamp(value["issued_at"])
                    < tool_timestamp(source.payload["deadline"])
                )
                or tool_timestamp(value["updated_at"]) < tool_timestamp(value["issued_at"])
                or value["state"] == "active"
                and value["updated_at"] != value["issued_at"]
            ):
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise AgentToolContractValidationError("remembered_tool_approval_invalid") from None
        object.__setattr__(self, "payload", value)

    @property
    def digest(self):
        return tool_value_digest(self.payload["schema_id"], self.payload)

    @property
    def operation_schema_id(self):
        return (
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
            if self.payload["schema_id"] == TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA
            else TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
        )

    def revoke(self, *, now):
        if self.payload["state"] != "active":
            raise AgentToolContractValidationError("remembered_tool_approval_not_active")
        return RememberedToolApproval(
            {**self.payload, "state": "revoked", "revision": 2, "updated_at": now}
        )

    def require_operation(self, approval):
        value = approval.payload
        if (
            not approval.remembered
            or value["schema_id"] != self.operation_schema_id
            or value["remembered_approval_id"] != self.payload["consent_id"]
            or value["remembered_approval_revision"] != self.payload["revision"]
            or value["remembered_approval_digest"] != self.digest
            or self.payload["state"] != "active"
            or tool_timestamp(value["issued_at"]) < tool_timestamp(self.payload["issued_at"])
        ):
            raise AgentToolContractValidationError("remembered_tool_approval_mismatch")
