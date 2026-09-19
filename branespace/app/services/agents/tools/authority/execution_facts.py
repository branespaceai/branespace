"""Immutable expected execution values; never a current permission verdict.

Admission derives these values through the existing kernel contracts. Run
owners can reuse their bytes while reading current grants independently.
"""

from __future__ import annotations

import json
from typing import NamedTuple

from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunBinding,
    sequential_function_tool_context_egress_scope_v4,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.scopes import ModelToolsAuthorityScope


class FunctionToolGrantFacts(NamedTuple):
    schema_id: str
    digest: str
    payload_bytes: bytes


class FunctionToolExecutionFacts(NamedTuple):
    binding_bytes: bytes
    binding_digest: str
    caller_plugin_id: str
    model_scope: FunctionToolGrantFacts
    context_scope: FunctionToolGrantFacts


def admit_function_tool_execution_facts(
    binding: SequentialAgentRunBinding,
) -> FunctionToolExecutionFacts:
    """Validate one binding and detach its fixed expected grant coordinates."""
    if type(binding) is not SequentialAgentRunBinding:
        raise ValueError("function_tool_execution_facts_invalid")
    # Detach before deriving related values so their bytes all describe one
    # admitted input, never a mixture of observations of a caller-owned DTO.
    detached = SequentialAgentRunBinding(json.loads(canonical_json_bytes(binding.payload)))
    digest = detached.digest
    payload = detached.payload
    model = ModelToolsAuthorityScope(
        payload["model_authority_scope_schema_id"], payload["model_tools_authority_scope"]
    )
    context = sequential_function_tool_context_egress_scope_v4(detached)
    return FunctionToolExecutionFacts(
        canonical_json_bytes(payload),
        digest,
        payload["agent_provider_plugin_id"],
        FunctionToolGrantFacts(model.schema_id, model.digest, canonical_json_bytes(model.payload)),
        FunctionToolGrantFacts(
            context.schema_id, context.digest, canonical_json_bytes(context.payload)
        ),
    )


def require_function_tool_execution_facts(
    binding: SequentialAgentRunBinding,
    facts: FunctionToolExecutionFacts | None = None,
) -> FunctionToolExecutionFacts:
    """Authenticate a handoff once; this is not a hot currentness check.

    A receiving owner independently joins all supplied values to its binding.
    A tuple or a matching binding digest alone cannot mint different grant facts.
    """
    current = admit_function_tool_execution_facts(binding)
    if facts is None:
        return current
    if (
        type(facts) is not FunctionToolExecutionFacts
        or type(facts.binding_bytes) is not bytes
        or type(facts.binding_digest) is not str
        or type(facts.caller_plugin_id) is not str
        or any(
            type(scope) is not FunctionToolGrantFacts
            or type(scope.schema_id) is not str
            or type(scope.digest) is not str
            or type(scope.payload_bytes) is not bytes
            for scope in (facts.model_scope, facts.context_scope)
        )
        or facts != current
    ):
        raise ValueError("function_tool_execution_facts_invalid")
    return facts


def function_tool_profile_binding_payload(profile, computer, memory_fields):
    """Assemble closed binding facts after the caller checks its live preparations."""
    agent, model = profile.agent.role, profile.agent.model
    sidecar = agent.contract_sidecar_snapshot
    model_sidecar = model.provider_contract
    document = profile.record.document
    return {
        "schema_id": "agent.run.sequential.binding.v2",
        "schema_version": 2,
        "execution_profile": document.execution_profile,
        "capability_name": "agent.run",
        "host_generation_id": computer.binding["host_generation_id"],
        "agent_provider_id": document.agent_provider_id,
        "agent_provider_plugin_id": document.agent_provider_plugin_id,
        "agent_manifest_digest": agent.activation_snapshot.manifest_digest,
        "agent_runtime_artifact_revision": agent.activation_snapshot.runtime_artifact_revision,
        "agent_contract_steward_plugin_id": sidecar.steward_plugin_id,
        "agent_contract_id": sidecar.contract_id,
        "agent_contract_digest": sidecar.contract_digest,
        "agent_runtime_sidecar_steward_plugin_id": sidecar.steward_plugin_id,
        "agent_runtime_sidecar_contract_id": sidecar.contract_id,
        "agent_runtime_sidecar_contract_digest": sidecar.contract_digest,
        "agent_worker_handler_facet_id": profile.agent.worker_recipe.facet_id,
        "agent_settings_revision": profile.worker_settings.payload["revision"],
        "model_provider_id": document.model_provider_id,
        "model_provider_plugin_id": document.model_provider_plugin_id,
        "model_id": document.model_id,
        "model_manifest_digest": model.provider_activation.manifest_digest,
        "model_runtime_artifact_revision": model.provider_activation.runtime_artifact_revision,
        "model_contract_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_contract_id": model_sidecar.contract_id,
        "model_contract_digest": model_sidecar.contract_digest,
        "model_runtime_sidecar_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_runtime_sidecar_contract_id": model_sidecar.contract_id,
        "model_runtime_sidecar_contract_digest": model_sidecar.contract_digest,
        "model_authority_scope_schema_id": model.authority_scope.schema_id,
        "model_authority_scope_digest": model.authority_scope.digest,
        "model_tools_authority_scope": model.authority_scope.payload,
        "function_tool_binding_set_digest": document.function_tool_bindings.digest,
        "function_tool_bindings": [
            item.payload for item in document.function_tool_bindings.bindings
        ],
        "runtime_requirement_digest": agent.runtime_requirement_snapshot.digest,
        "computer_binding": computer.binding,
        "computer_output_flow_id": SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
        "image_generation_binding": (
            None if profile.image_generation is None else profile.image_generation.binding.payload
        ),
        "web_search_binding": None
        if profile.web_search is None
        else profile.web_search.binding.payload,
        **memory_fields,
    }
