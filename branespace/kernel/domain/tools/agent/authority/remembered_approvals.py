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
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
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
    tool_timestamp,
)

REMEMBERED_TOOL_APPROVAL_SCHEMA = "agent.tool.remembered_approval.v1"
TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA = "agent.tool.typed_remembered_approval.v1"
REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA = "agent.tool.request_remembered_approval.v1"
REQUEST_CONNECTION_APPROVAL_SCHEMA = "agent.tool.request_connection_approval.v1"
CONVERSATION_CONNECTION_APPROVAL_SCHEMA = "agent.tool.conversation_connection_approval.v1"
REMEMBERED_TOOL_APPROVAL_EVENT = "kernel.agent_tool.remembered_approval.transitioned"
_SCOPES = {
    REMEMBERED_TOOL_APPROVAL_SCHEMA: ("conversation", "profile"),
    TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA: ("conversation",),
    REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA: ("request",),
    REQUEST_CONNECTION_APPROVAL_SCHEMA: ("request",),
    CONVERSATION_CONNECTION_APPROVAL_SCHEMA: ("conversation",),
}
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
# Only standing consents have a profile_id in the Profile management index.
_REQUEST_FIELDS = (_FIELDS - {"profile_id"}) | {"source_profile_id"}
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


def connection_member_authority(agent_use, leaf_schema, leaf, requirement, effect, egress):
    # The leaf requirement includes Job, Run and worker IDs. Each operation validates
    # its own live requirement. Only request consent may pin those IDs across calls.
    return tool_value_digest(
        "agent.tool.conversation_connection_member.v1"
        if requirement is None
        else "agent.tool.request_connection_member.v1",
        {
            "agent_use": agent_use,
            "leaf_schema": leaf_schema,
            "leaf": leaf,
            "requirement": requirement,
            "effect": effect,
            "egress": egress,
        },
    )


def _member_authority(value, *, conversation):
    return connection_member_authority(
        value["agent_use_scope_digest"],
        value["leaf_scope_schema_id"],
        value["leaf_scope_digest"],
        None if conversation else value["leaf_consumer_requirement_digest"],
        value["effect_class"],
        value["data_egress_class"],
    )


def conversation_connection_identity(members):
    return tool_value_digest(CONVERSATION_CONNECTION_APPROVAL_SCHEMA, members)


def _require_members(value, source):
    members = value["members"]
    standing = value["scope"] == "conversation"
    if (
        source["source_class"] != "remote_mcp"
        or not isinstance(members, Mapping)
        or not (2 if standing else 1) <= len(members) <= MAX_SELECTED_TOOLS
    ):
        raise ValueError
    for binding, member in members.items():
        require_digest(binding)
        if not isinstance(member, Mapping) or set(member) != {"identity", "authority"}:
            raise ValueError
        require_digest(member["identity"])
        require_digest(member["authority"])
    anchor = members[source["saved_profile_tool_binding_digest"]]
    identity = conversation_connection_identity(members) if standing else anchor["identity"]
    if (
        anchor["authority"] != _member_authority(source, conversation=standing)
        or identity != value["tool_identity_digest"]
    ):
        raise ValueError


@dataclass(frozen=True, slots=True, repr=False)
class RememberedToolApproval:
    payload: Mapping

    def __post_init__(self):
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            if not isinstance(value, Mapping):
                raise ValueError
            schema = value["schema_id"]
            request = value["scope"] == "request"
            group = schema in (
                REQUEST_CONNECTION_APPROVAL_SCHEMA,
                CONVERSATION_CONNECTION_APPROVAL_SCHEMA,
            )
            fields = _REQUEST_FIELDS if request else _FIELDS
            if (
                value["scope"] not in _SCOPES[schema]
                or set(value) != (fields | {"members"} if group else fields)
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["state"] not in {"active", "revoked"}
                or type(value["revision"]) is not int
                or value["revision"] != (1 if value["state"] == "active" else 2)
                or (value["conversation_id"] is None) != (value["scope"] == "profile")
            ):
                raise ValueError
            require_correlation_id(value["consent_id"])
            validate_preset_id(value["source_profile_id" if request else "profile_id"])
            if value["conversation_id"] is not None:
                require_correlation_id(value["conversation_id"])
            require_digest(value["tool_identity_digest"])
            bounded_text(value["tool_name"], 1024, minimum=1)
            bounded_text(value["source_id"], 1024, minimum=1)
            source = ToolOperationApproval(value["source_approval"])
            if group:
                _require_members(value, source.payload)
            typed = source.payload["source_class"] == "typed_capability"
            if (
                (request or group)
                and (
                    source.payload["presenter_origin"] != "local.http"
                    or source.payload["presenter_decision_proof_digest"] is None
                )
                or source.payload["schema_id"] != TOOL_OPERATION_APPROVAL_SCHEMA_ID
                or source.payload["state"] != "approved"
                or schema == REMEMBERED_TOOL_APPROVAL_SCHEMA
                and typed
                or schema == TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA
                and not typed
                or source.payload["source_class"] not in ("typed_capability", "remote_mcp")
                or typed
                and (
                    source.payload["authentication_class"] != "none"
                    or source.payload["leaf_scope_schema_id"]
                    != TypedToolExecutionAuthorityScope.schema_id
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
    def source_profile_id(self):
        return self.payload[
            "source_profile_id" if self.payload["scope"] == "request" else "profile_id"
        ]

    @property
    def operation_schema_id(self):
        return (
            TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
            if self.payload["source_approval"]["source_class"] == "typed_capability"
            else TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
        )

    def revoke(self, *, now):
        if self.payload["state"] != "active":
            raise AgentToolContractValidationError("remembered_tool_approval_not_active")
        return RememberedToolApproval(
            {**self.payload, "state": "revoked", "revision": 2, "updated_at": now}
        )

    def admits_identity(self, binding_digest, identity):
        if "members" in self.payload:
            member = self.payload["members"].get(binding_digest)
            return member is not None and member["identity"] == identity
        return self.payload["tool_identity_digest"] == identity

    def require_operation(self, approval):
        value = approval.payload
        source = self.payload["source_approval"]
        member_fields = (
            "saved_profile_tool_binding_digest",
            "agent_use_scope_digest",
            "leaf_scope_schema_id",
            "leaf_scope_digest",
            "leaf_consumer_requirement_digest",
            "effect_class",
            "data_egress_class",
        )
        request = self.payload["scope"] == "request"
        if "members" in self.payload:
            member = self.payload["members"].get(value["saved_profile_tool_binding_digest"])
            if member is None or member["authority"] != _member_authority(
                value, conversation=not request
            ):
                raise AgentToolContractValidationError("remembered_tool_approval_mismatch")
            member_fields = ()  # Each saved binding commits its own policy and authority.
        if request and (
            value["call_ordinal"] <= source["call_ordinal"]
            or any(
                value[field] != source[field]
                for field in ("job_id", "run_id", "worker_generation", "presenter_session_id")
            )
        ):
            raise AgentToolContractValidationError("remembered_tool_approval_mismatch")
        if (request or "members" in self.payload) and (
            value["approval_id"] == source["approval_id"]
            or any(
                value[field] != source[field]
                for field in (
                    "presenter_origin",
                    "saved_profile_tool_binding_set_digest",
                    "destination_model",
                    *member_fields,
                    "execution_profile",
                    "provider",
                    "source_class",
                    "authentication_class",
                    "endpoint_digest",
                    "result_disclosure_class",
                    *CONNECTION_COMMITMENT_FIELDS,
                )
            )
        ):
            raise AgentToolContractValidationError("remembered_tool_approval_mismatch")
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
