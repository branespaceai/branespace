"""Selector-only commands and bounded, internally consistent grant projections."""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

from .function_tool_schemas import Digest, OpaqueId, PresetId, PresetRevision


class FunctionToolGrantReviewQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: PresetRevision
    computer_allowance: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    delegation_lifetime_seconds: int = Field(ge=1, le=MAX_EXACT_INTEGER)


class FunctionToolAccessStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, from_attributes=True)
    preset_id: PresetId
    preset_revision: PresetRevision
    presenter_session_id: OpaqueId
    computer_allowance: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    delegation_lifetime_seconds: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    pending_permissions: int = Field(ge=0, le=72)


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
    capability_name: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,254}$")
    risk_class: Literal["low", "medium", "high", "critical"]
    authority_scope_schema_id: Literal[
        "model.infer.tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v2",
        "model.infer.contextual_tools.authority_scope.v3",
        "model.infer.contextual_tools.authority_scope.v4",
        "agent.run.conversation_context_egress_authority_scope.v4",
        "agent.run.conversation_context_egress_authority_scope.v5",
        "agent.run.tool_use.authority_scope.v1",
        "mcp.tool.invoke.authority_scope.v1",
        "agent.tool.read.authority_scope.v1",
        "agent.tool.execution.authority_scope.v1",
        "image.generate.authority_scope.v2",
        "web.search.authority_scope.v1",
        "model.infer.authority_scope.v1",
        "model.embed.authority_scope.v1",
        "context.compact.authority_scope.v1",
    ]
    authority_scope_digest: Digest


class FunctionToolGrantRequirementResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    requirement_id: OpaqueId
    role: Literal[
        "model_tools",
        "conversation_context",
        "context_compaction",
        "compaction_summary",
        "agent_use",
        "leaf_effect",
        "native_image_generation",
        "native_web_search",
        "memory_retention",
        "memory_embedding",
    ]
    grant: FunctionToolScopedGrantResponse
    grant_status: Literal["missing", "active", "revoked", "historical"]
    grant_revision: int | None = Field(ge=1)
    tool_binding_id: OpaqueId | None
    destination: str = Field(min_length=1, max_length=4096)
    effect_class: str = Field(min_length=1, max_length=128)
    data_egress_class: str = Field(min_length=1, max_length=128)
    operation_approval_class: Literal["per_operation", "run_delegated"] | None
    revocation_scope: Literal["all_exact_grant_dependents"]
    authentication_class: Literal["none", "static_bearer", "oauth_bearer"] | None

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
                    "model.infer.contextual_tools.authority_scope.v2",
                    "model.infer.contextual_tools.authority_scope.v3",
                    "model.infer.contextual_tools.authority_scope.v4",
                }
                if self.role == "model_tools"
                else {
                    "agent.run.conversation_context_egress_authority_scope.v4",
                    "agent.run.conversation_context_egress_authority_scope.v5",
                }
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
        elif self.role in {"context_compaction", "compaction_summary"}:
            retention = self.role == "context_compaction"
            if (
                self.grant.capability_name != ("context.compact" if retention else "model.infer")
                or scope
                != (
                    "context.compact.authority_scope.v1"
                    if retention
                    else "model.infer.authority_scope.v1"
                )
                or self.grant.risk_class != "high"
                or self.tool_binding_id is not None
                or self.operation_approval_class is not None
                or self.authentication_class is not None
                or self.effect_class
                != ("private_context_retention" if retention else "model_inference")
                or retention
                and self.data_egress_class != "none"
            ):
                raise ValueError("Compaction grant role is inconsistent.")
        elif self.role in {"native_image_generation", "native_web_search"}:
            capability, expected_scope, effect = (
                ("image.generate", "image.generate.authority_scope.v2", "image_generation")
                if self.role == "native_image_generation"
                else ("web.search", "web.search.authority_scope.v1", "web_search")
            )
            if (
                self.grant.capability_name != capability
                or scope != expected_scope
                or self.grant.risk_class != "high"
                or self.tool_binding_id is not None
                or self.operation_approval_class is not None
                or self.effect_class != effect
                or self.authentication_class is not None
            ):
                raise ValueError("Native grant role is inconsistent.")
        elif self.role in {"memory_retention", "memory_embedding"}:
            capability = "model.infer" if self.role == "memory_retention" else "model.embed"
            if (
                self.grant.capability_name != capability
                or scope != capability + ".authority_scope.v1"
                or self.grant.risk_class != "high"
                or self.tool_binding_id is not None
                or self.operation_approval_class is not None
                or self.authentication_class is not None
                or self.effect_class != self.role
            ):
                raise ValueError("Memory child grant role is inconsistent.")
        else:
            use = self.role == "agent_use"
            typed_read = not use and scope == "agent.tool.read.authority_scope.v1"
            typed_execution = not use and scope == "agent.tool.execution.authority_scope.v1"
            mcp = not use and scope == "mcp.tool.invoke.authority_scope.v1"
            if (
                not use
                and not (typed_read or typed_execution or mcp)
                or use
                and (
                    scope != "agent.run.tool_use.authority_scope.v1"
                    or self.grant.capability_name != "agent.run.tool_use"
                    or self.grant.risk_class != "critical"
                )
                or self.tool_binding_id is None
                or self.operation_approval_class
                not in (
                    {"per_operation", "run_delegated"}
                    if self.effect_class == "read_only"
                    else {"per_operation"}
                )
                or self.effect_class
                not in {
                    "read_only",
                    "idempotent_write",
                    "non_idempotent_write",
                    "unclassified_external",
                }
                or self.authentication_class is None
                or self.data_egress_class not in {"none", "external_provider"}
                or typed_read
                and (
                    self.effect_class != "read_only"
                    or self.authentication_class == "static_bearer"
                    or self.data_egress_class
                    != ("none" if self.authentication_class == "none" else "external_provider")
                )
                or typed_execution
                and self.authentication_class != "none"
                or mcp
                and (
                    self.grant.capability_name != "mcp.tool.invoke"
                    or self.grant.risk_class != "critical"
                    or self.effect_class != "unclassified_external"
                    or self.data_egress_class != "external_provider"
                )
            ):
                raise ValueError("Tool grant role is inconsistent.")
        return self


class FunctionToolGrantReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    grant_requirements_snapshot_id: OpaqueId
    preset_id: PresetId
    preset_revision: PresetRevision
    binding_digest: Digest
    requirements: list[FunctionToolGrantRequirementResponse] = Field(min_length=2, max_length=72)
    expires_in_seconds: int = Field(ge=0, le=60)
    presenter_session_id: OpaqueId
    computer_selection_id: Digest
    computer_resource_reference: OpaqueId
    computer_display_label: str = Field(min_length=1, max_length=255)
    computer_allowance: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    delegation_lifetime_seconds: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    predicate_count: Literal[1]
    computer_approval_class: Literal["per_operation"]

    @model_validator(mode="after")
    def complete_requirements(self):
        requirements = self.requirements
        ids = [item.requirement_id for item in requirements]
        if len(ids) != len(set(ids)) or (
            [item.role for item in requirements[:2]] != ["model_tools", "conversation_context"]
        ):
            raise ValueError("Grant review is incomplete.")
        caller = requirements[0].grant.caller_plugin_id
        memory_roles = {"memory_retention", "memory_embedding"}
        memories = [item for item in requirements if item.role in memory_roles]
        if any(
            item.grant.caller_plugin_id != caller
            for item in requirements
            if item.role not in memory_roles and item.role != "compaction_summary"
        ):
            raise ValueError("Grant caller changed.")
        if memories and (
            len(memories) != 2
            or memories[0].grant.caller_plugin_id != memories[1].grant.caller_plugin_id
            or memories[0].grant.caller_plugin_id == caller
        ):
            raise ValueError("Memory child grant callers differ.")
        first, second = requirements[:2]
        if (first.destination, first.data_egress_class, first.grant.risk_class) != (
            second.destination,
            second.data_egress_class,
            second.grant.risk_class,
        ):
            raise ValueError("Model grant pair is inconsistent.")
        compaction = [
            item
            for item in requirements
            if item.role in {"context_compaction", "compaction_summary"}
        ]
        if compaction and (
            len(compaction) != 2
            or compaction != requirements[2:4]
            or [item.role for item in compaction] != ["context_compaction", "compaction_summary"]
            or compaction[1].destination != first.destination
            or compaction[1].data_egress_class != first.data_egress_class
        ):
            raise ValueError("Compaction grant pair is inconsistent.")
        role_offset = 2 + len(compaction)
        bindings = []
        tools = [
            item for item in requirements[role_offset:] if item.role in {"agent_use", "leaf_effect"}
        ]
        natives = requirements[role_offset + len(tools) :]
        native_order = [
            "native_image_generation",
            "native_web_search",
            "memory_retention",
            "memory_embedding",
        ]
        roles = [item.role for item in natives]
        if (
            tools + natives != requirements[role_offset:]
            or len(tools) % 2
            or roles != [role for role in native_order if role in roles]
        ):
            raise ValueError("Native grant inventory is inconsistent.")
        for index in range(0, len(tools), 2):
            use, leaf = tools[index : index + 2]
            if (
                use.role != "agent_use"
                or leaf.role != "leaf_effect"
                or use.effect_class != leaf.effect_class
                or use.operation_approval_class != leaf.operation_approval_class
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
