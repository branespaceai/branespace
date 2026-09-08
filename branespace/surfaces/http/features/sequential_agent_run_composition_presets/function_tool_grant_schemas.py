"""Selector-only commands and bounded, internally consistent grant projections."""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .function_tool_schemas import Digest, OpaqueId, PresetId, PresetRevision


class FunctionToolGrantReviewQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: PresetRevision
    computer_allowance: int = Field(ge=1, le=16)
    delegation_lifetime_seconds: int = Field(ge=1, le=3600)


class FunctionToolAuthorizeAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    grant_requirements_snapshot_id: OpaqueId
    expected_preset_revision: PresetRevision
    idempotency_key: str = Field(min_length=1, max_length=200)


class FunctionToolGrantRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_preset_revision: PresetRevision
    expected_grant_revision: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=200)


class FunctionToolScopedGrantResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    caller_plugin_id: str = Field(min_length=1, max_length=255)
    capability_name: Literal["model.infer", "agent.run.tool_use", "mcp.tool.invoke"]
    risk_class: Literal["low", "medium", "high", "critical"]
    authority_scope_schema_id: Literal[
        "model.infer.tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v1",
        "agent.run.conversation_context_egress_authority_scope.v3",
        "agent.run.tool_use.authority_scope.v1",
        "mcp.tool.invoke.authority_scope.v1",
    ]
    authority_scope_digest: Digest


class FunctionToolGrantRequirementResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    requirement_id: OpaqueId
    role: Literal["model_tools", "conversation_context", "agent_use", "leaf_effect"]
    grant: FunctionToolScopedGrantResponse
    grant_status: Literal["missing", "active", "revoked"]
    grant_revision: int | None = Field(ge=1)
    tool_binding_id: OpaqueId | None
    destination: str = Field(min_length=1, max_length=4096)
    effect_class: str = Field(min_length=1, max_length=128)
    data_egress_class: str = Field(min_length=1, max_length=128)
    operation_approval_class: Literal["per_operation"] | None
    revocation_scope: Literal["all_exact_grant_dependents"]
    authentication_class: Literal["none", "static_bearer"] | None

    @model_validator(mode="after")
    def exact_role(self):
        if (self.grant_status == "missing") != (self.grant_revision is None):
            raise ValueError("Grant revision is inconsistent.")
        scope = self.grant.authority_scope_schema_id
        if self.role in {"model_tools", "conversation_context"}:
            expected = (
                {
                    "model.infer.tools.authority_scope.v1",
                    "model.infer.contextual_tools.authority_scope.v1",
                }
                if self.role == "model_tools"
                else {"agent.run.conversation_context_egress_authority_scope.v3"}
            )
            if (
                self.grant.capability_name != "model.infer"
                or scope not in expected
                or self.tool_binding_id is not None
                or self.operation_approval_class is not None
                or self.effect_class != "model_inference"
                or self.authentication_class is not None
            ):
                raise ValueError("Model grant role is inconsistent.")
        else:
            capability = "agent.run.tool_use" if self.role == "agent_use" else "mcp.tool.invoke"
            if (
                self.grant.capability_name != capability
                or scope != capability + ".authority_scope.v1"
                or self.grant.risk_class != "critical"
                or self.tool_binding_id is None
                or self.operation_approval_class != "per_operation"
                or self.effect_class != "unclassified_external"
                or self.authentication_class is None
            ):
                raise ValueError("MCP grant role is inconsistent.")
        return self


class FunctionToolGrantReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    grant_requirements_snapshot_id: OpaqueId
    preset_id: PresetId
    preset_revision: PresetRevision
    binding_digest: Digest
    requirements: list[FunctionToolGrantRequirementResponse] = Field(min_length=2, max_length=66)
    expires_in_seconds: int = Field(ge=0, le=60)
    presenter_session_id: OpaqueId
    computer_selection_id: Digest
    computer_resource_reference: OpaqueId
    computer_display_label: str = Field(min_length=1, max_length=255)
    computer_allowance: int = Field(ge=1, le=16)
    delegation_lifetime_seconds: int = Field(ge=1, le=3600)
    predicate_count: Literal[1]
    computer_approval_class: Literal["per_operation"]

    @model_validator(mode="after")
    def complete_requirements(self):
        requirements = self.requirements
        ids = [item.requirement_id for item in requirements]
        if (
            len(ids) != len(set(ids))
            or len(ids) % 2
            or ([item.role for item in requirements[:2]] != ["model_tools", "conversation_context"])
        ):
            raise ValueError("Grant review is incomplete.")
        caller = requirements[0].grant.caller_plugin_id
        if any(item.grant.caller_plugin_id != caller for item in requirements):
            raise ValueError("Grant caller changed.")
        first, second = requirements[:2]
        if (first.destination, first.data_egress_class, first.grant.risk_class) != (
            second.destination,
            second.data_egress_class,
            second.grant.risk_class,
        ):
            raise ValueError("Model grant pair is inconsistent.")
        bindings = []
        for index in range(2, len(requirements), 2):
            use, leaf = requirements[index : index + 2]
            if (
                use.role != "agent_use"
                or leaf.role != "leaf_effect"
                or use.authentication_class != leaf.authentication_class
                or (use.tool_binding_id, use.destination, use.data_egress_class)
                != (leaf.tool_binding_id, leaf.destination, leaf.data_egress_class)
            ):
                raise ValueError("Tool grant pair is inconsistent.")
            bindings.append(use.tool_binding_id)
        if len(bindings) != len(set(bindings)):
            raise ValueError("Tool grant bindings repeat.")
        return self

    @classmethod
    def from_projection(cls, projection):
        values = asdict(projection)
        values["requirements"] = list(values["requirements"])
        return cls.model_validate(values)


class FunctionToolGrantMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preset_id: PresetId
    preset_revision: PresetRevision
    operation: Literal["authorize_all", "revoke"]
    duplicate: bool

    @classmethod
    def from_projection(cls, projection):
        return cls.model_validate(asdict(projection))
