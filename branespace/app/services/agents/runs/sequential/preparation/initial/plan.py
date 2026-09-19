"""Sealed binding and approval/computer plans for sequential Run preparation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _SequentialOuterEvidence,
)
from branespace.app.services.models.inference.bound_invocations import (
    _PresealedModelInferenceChild,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    build_sequential_run_prepare_result,
    generate_sequential_run_presenter_nonce,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    agent_run_sequential_execution_profile_supports_native_tools,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)

_MEMORY_DISABLED_FIELDS = (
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


def _request_schema_id(execution_profile: str) -> str:
    try:
        return {
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE: AGENT_RUN_REQUEST_SCHEMA_ID,
            AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONTEXTUAL_REQUEST_SCHEMA_ID
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID
            ),
        }[execution_profile]
    except KeyError as exc:
        raise ValueError("sequential request execution profile is unsupported.") from exc


def _memory_disabled_binding_fields() -> Mapping[str, Any]:
    return {
        "memory_mode": "disabled",
        **{field_name: None for field_name in _MEMORY_DISABLED_FIELDS},
    }


def _binding(
    *,
    evidence: _SequentialOuterEvidence,
    model_child: _PresealedModelInferenceChild,
    computer: SequentialRunComputerResourcePreparation,
    worker_settings: AgentRunSequentialWorkerSettings,
    memory_fields: Mapping[str, Any],
    image_generation: PreparedSequentialNativeTool | None,
    web_search: PreparedSequentialNativeTool | None,
) -> SequentialAgentRunBinding:
    if set(memory_fields) != {"memory_mode", *_MEMORY_DISABLED_FIELDS}:
        raise ValueError
    agent = evidence.agent
    model = evidence.model
    agent_sidecar = agent.contract_sidecar_snapshot
    model_sidecar = model.contract_sidecar_snapshot
    model_activation = model.activation_snapshot
    tool_profile = agent_run_sequential_execution_profile_supports_native_tools(
        agent.runtime_requirement_snapshot.execution_profile
    )
    if not tool_profile and (image_generation is not None or web_search is not None):
        raise ValueError
    payload = {
        "schema_id": SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
        "schema_version": 1,
        "execution_profile": agent.runtime_requirement_snapshot.execution_profile,
        "capability_name": "agent.run",
        "host_generation_id": computer.binding["host_generation_id"],
        "agent_provider_id": agent.provider_snapshot.provider_id,
        "agent_provider_plugin_id": agent.provider_snapshot.provider_plugin_id,
        "agent_manifest_digest": agent.activation_snapshot.manifest_digest,
        "agent_runtime_artifact_revision": (agent.activation_snapshot.runtime_artifact_revision),
        "agent_contract_steward_plugin_id": agent_sidecar.steward_plugin_id,
        "agent_contract_id": agent_sidecar.contract_id,
        "agent_contract_digest": agent_sidecar.contract_digest,
        "agent_runtime_sidecar_steward_plugin_id": agent_sidecar.steward_plugin_id,
        "agent_runtime_sidecar_contract_id": agent_sidecar.contract_id,
        "agent_runtime_sidecar_contract_digest": agent_sidecar.contract_digest,
        "agent_worker_handler_facet_id": AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
        "agent_settings_revision": worker_settings.payload["revision"],
        "model_provider_id": model.provider_snapshot.provider_id,
        "model_provider_plugin_id": model.provider_snapshot.provider_plugin_id,
        "model_id": model.model_id,
        "model_manifest_digest": model_activation.manifest_digest,
        "model_runtime_artifact_revision": model_activation.runtime_artifact_revision,
        "model_contract_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_contract_id": model_sidecar.contract_id,
        "model_contract_digest": model_sidecar.contract_digest,
        "model_runtime_sidecar_steward_plugin_id": model_sidecar.steward_plugin_id,
        "model_runtime_sidecar_contract_id": model_sidecar.contract_id,
        "model_runtime_sidecar_contract_digest": model_sidecar.contract_digest,
        "model_authority_scope_schema_id": model_child.authority_scope.schema_id,
        "model_authority_scope_digest": model_child.authority_scope.digest,
        **memory_fields,
        "computer_binding": dict(computer.binding),
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "runtime_requirement_digest": agent.runtime_requirement_snapshot.digest,
    }
    if tool_profile:
        payload.update(
            {
                "image_generation_binding": (
                    None if image_generation is None else image_generation.binding.payload
                ),
                "web_search_binding": None if web_search is None else web_search.binding.payload,
            }
        )
    return SequentialAgentRunBinding(payload)


def _prepare_result_and_computer_plan(
    *,
    binding: SequentialAgentRunBinding,
    evidence: _SequentialOuterEvidence,
    computer: SequentialRunComputerResourcePreparation,
    request: AgentRunRequest,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    challenge_token: SequentialRunChallengeToken,
    issued: datetime,
    challenge_expires: datetime,
    provisional_delegation_expires: datetime,
    command_origin: str,
    authority_scope: str,
    presenter_session_id: str | None,
) -> tuple[SequentialRunPrepareResult, AgentRunSequentialComputerPlan]:
    memory_mode = binding.payload["memory_mode"]
    descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
    tool_profile = agent_run_sequential_execution_profile_supports_native_tools(
        binding.payload["execution_profile"]
    )
    prepare_request_payload = {
        "schema_id": (
            SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
            if tool_profile
            else SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID
        ),
        "schema_version": 1,
        "agent_provider_id": binding.payload["agent_provider_id"],
        "model_provider_id": binding.payload["model_provider_id"],
        "model_id": binding.payload["model_id"],
        "presenter_session_id": presenter_session_id,
        "memory_mode": memory_mode,
        "memory_recall_provider_id": binding.payload["memory_recall_provider_id"],
        "memory_observe_provider_id": binding.payload["memory_observe_provider_id"],
        "memory_scope_id": binding.payload["memory_scope_id"],
        "resource_reference": binding.computer_binding["resource_reference"],
        "computer_cwd": computer_cwd,
        "computer_predicates": list(computer_predicates),
        "computer_allowance": computer_allowance,
        "delegation_lifetime_seconds": delegation_lifetime_seconds,
        "request": request.payload,
    }
    if tool_profile:
        for prefix in ("image_generation", "web_search"):
            tool_binding = binding.payload[f"{prefix}_binding"]
            prepare_request_payload.update(
                {
                    f"{prefix}_provider_id": (
                        None if tool_binding is None else tool_binding["provider_id"]
                    ),
                    f"{prefix}_provider_plugin_id": (
                        None if tool_binding is None else tool_binding["provider_plugin_id"]
                    ),
                    f"{prefix}_model_id": (
                        None if tool_binding is None else tool_binding["model_id"]
                    ),
                }
            )
    prepare_request = SequentialRunPrepareRequest(prepare_request_payload)
    packet = new_sequential_run_challenge_packet(
        challenge_id=str(uuid4()),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=challenge_token,
    )
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": binding.payload["execution_profile"],
            "challenge_id": packet.challenge_id,
            "invocation_id": str(uuid4()),
            "host_generation_id": binding.payload["host_generation_id"],
            "command_name": SEQUENTIAL_RUN_COMMAND_NAME,
            "command_origin": command_origin,
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "authority_scope": authority_scope,
            "presenter_id": computer.policy.payload["presenter_id"],
            "approval_method": computer.policy.payload["approval_method"],
            "warning_id": computer.policy.payload["warning_id"],
            "presenter_nonce": generate_sequential_run_presenter_nonce(),
            "presenter_session_id": presenter_session_id,
            "agent_worker_trust_class": SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
            "agent_provider_id": binding.payload["agent_provider_id"],
            "agent_provider_plugin_id": binding.payload["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": binding.payload["agent_runtime_artifact_revision"],
            "model_provider_id": binding.payload["model_provider_id"],
            "model_provider_plugin_id": binding.payload["model_provider_plugin_id"],
            "model_id": binding.payload["model_id"],
            "model_provider_class": evidence.model.authority_snapshot.provider_class,
            "model_data_egress_class": evidence.model.authority_snapshot.data_egress_class,
            "memory_mode": memory_mode,
            "memory_plugin_id": binding.payload["memory_plugin_id"],
            "memory_recall_provider_id": binding.payload["memory_recall_provider_id"],
            "memory_observe_provider_id": binding.payload["memory_observe_provider_id"],
            "memory_scope_id": binding.payload["memory_scope_id"],
            "resource_reference": binding.computer_binding["resource_reference"],
            "resource_descriptor_digest": binding.computer_binding["resource_descriptor_digest"],
            "principal_class": binding.computer_binding["principal_class"],
            "computer_cwd": prepare_request.payload["computer_cwd"],
            "computer_predicates": prepare_request.payload["computer_predicates"],
            "computer_allowance": prepare_request.payload["computer_allowance"],
            "delegation_lifetime_seconds": prepare_request.payload["delegation_lifetime_seconds"],
            "concurrency": 1,
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": computer.policy.digest,
            "limits_digest": computer.limits.digest,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "issued_at": _format_utc_second(issued),
            "challenge_expires_at": _format_utc_second(challenge_expires),
            "request_schema_id": _request_schema_id(binding.payload["execution_profile"]),
            "request": request.payload,
        }
    )
    computer_plan = AgentRunSequentialComputerPlan(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "role_alias": "computer",
            "safe_resource_descriptor": descriptor.payload,
            "approved_cwd": prepare_request.payload["computer_cwd"],
            "approved_predicates": prepare_request.payload["computer_predicates"],
            "allowance_total": prepare_request.payload["computer_allowance"],
            "delegation_expires_at": _format_utc_second(provisional_delegation_expires),
            "principal_class": binding.computer_binding["principal_class"],
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "mediated_callbacks_only": True,
            "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
        }
    )
    return build_sequential_run_prepare_result(packet, plan), computer_plan


def _format_utc_second(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")
