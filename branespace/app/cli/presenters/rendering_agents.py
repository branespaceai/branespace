from __future__ import annotations

import json
from collections.abc import Sequence

from branespace.app.cli.presenters.rendering_values import format_cli_value, yes_no
from branespace.app.services.agent_run_composition_presets import (
    AgentRunCompositionPresetDefaultMutationResult,
    AgentRunCompositionPresetDefaultResult,
    AgentRunCompositionPresetListResult,
    AgentRunCompositionPresetMutationResult,
    AgentRunCompositionPresetResult,
)
from branespace.app.services.agent_runs.core import (
    AgentRunAuthorityCommandResult,
    AgentRunInspectionResult,
    AgentRunInvocationResult,
)
from branespace.app.services.agent_runs.memory_aware import (
    MemoryAwareAgentRunInvocationResult,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
    MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.app.services.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetDefaultMutationResult,
    ModelEmbeddingTargetPresetDefaultResult,
    ModelEmbeddingTargetPresetListResult,
    ModelEmbeddingTargetPresetMutationResult,
    ModelEmbeddingTargetPresetResult,
)
from branespace.app.services.models.embedding import ModelEmbeddingAuthorityCommandResult
from branespace.app.services.models.inference import (
    LocalModelInferenceInvocationResult,
    ModelInferenceAuthorityCommandResult,
)
from branespace.app.services.models.provider_account_catalog import (
    ModelProviderAccountCatalogResult,
)
from branespace.app.services.models.provider_options import ModelProviderOptionsResult
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def print_agent_run_composition_preset_result(
    result: AgentRunCompositionPresetResult,
    *,
    prefix: str = "",
) -> None:
    values = (
        ("family", result.family),
        ("execution_profile", result.execution_profile),
        ("preset_id", result.preset_id),
        ("display_name", result.display_name),
        ("agent_provider_id", result.agent_provider_id),
        ("agent_provider_plugin_id", result.agent_provider_plugin_id),
        ("model_provider_id", result.model_provider_id),
        ("model_provider_plugin_id", result.model_provider_plugin_id),
        ("model_id", result.model_id),
        ("revision", result.revision),
        ("status", result.status),
        ("created_at", result.created_at),
        ("updated_at", result.updated_at),
        ("deleted_at", result.deleted_at),
    )
    for label, value in values:
        print(f"{prefix}{label}: {format_cli_value(value)}")


def print_agent_run_composition_preset_mutation_result(
    result: AgentRunCompositionPresetMutationResult,
) -> None:
    print(f"changed: {yes_no(result.changed)}")
    print_agent_run_composition_preset_result(result.preset)


def print_agent_run_composition_preset_default_result(
    result: AgentRunCompositionPresetDefaultResult | None,
) -> None:
    if result is None:
        print("default: none")
        return
    print(f"default_preset_id: {format_cli_value(result.preset_id)}")
    print(f"default_preset_revision: {format_cli_value(result.preset_revision)}")
    print(f"default_set_at: {format_cli_value(result.set_at)}")


def print_agent_run_composition_preset_default_mutation_result(
    result: AgentRunCompositionPresetDefaultMutationResult,
) -> None:
    print(f"changed: {yes_no(result.changed)}")
    print_agent_run_composition_preset_default_result(result.default)


def print_agent_run_composition_preset_list_result(
    result: AgentRunCompositionPresetListResult,
) -> None:
    print(f"family: {format_cli_value(result.family)}")
    print(f"execution_profile: {format_cli_value(result.execution_profile)}")
    print(f"returned_count: {result.returned_count}")
    print(f"next_after_preset_id: {format_cli_value(result.next_after_preset_id)}")
    print_agent_run_composition_preset_default_result(result.default)
    if not result.presets:
        print("presets: none")
        return
    for index, preset in enumerate(result.presets):
        print(f"preset_{index}:")
        print_agent_run_composition_preset_result(preset, prefix="  ")


def print_model_embedding_target_preset_result(
    result: ModelEmbeddingTargetPresetResult,
    *,
    prefix: str = "",
) -> None:
    values = (
        ("family", result.family),
        ("preset_id", result.preset_id),
        ("display_name", result.display_name),
        ("embedding_provider_id", result.embedding_provider_id),
        ("embedding_provider_plugin_id", result.embedding_provider_plugin_id),
        ("embedding_model_id", result.embedding_model_id),
        ("revision", result.revision),
        ("status", result.status),
        ("created_at", result.created_at),
        ("updated_at", result.updated_at),
        ("deleted_at", result.deleted_at),
    )
    for label, value in values:
        print(f"{prefix}{label}: {format_cli_value(value)}")


def print_model_embedding_target_preset_mutation_result(
    result: ModelEmbeddingTargetPresetMutationResult,
) -> None:
    print(f"changed: {yes_no(result.changed)}")
    print_model_embedding_target_preset_result(result.preset)


def print_model_embedding_target_preset_default_result(
    result: ModelEmbeddingTargetPresetDefaultResult | None,
) -> None:
    if result is None:
        print("default: none")
        return
    print(f"default_preset_id: {format_cli_value(result.preset_id)}")
    print(f"default_preset_revision: {format_cli_value(result.preset_revision)}")
    print(f"default_set_at: {format_cli_value(result.set_at)}")


def print_model_embedding_target_preset_default_mutation_result(
    result: ModelEmbeddingTargetPresetDefaultMutationResult,
) -> None:
    print(f"changed: {yes_no(result.changed)}")
    print_model_embedding_target_preset_default_result(result.default)


def print_model_embedding_target_preset_list_result(
    result: ModelEmbeddingTargetPresetListResult,
) -> None:
    print(f"family: {format_cli_value(result.family)}")
    print(f"returned_count: {result.returned_count}")
    print(f"next_after_preset_id: {format_cli_value(result.next_after_preset_id)}")
    print_model_embedding_target_preset_default_result(result.default)
    if not result.presets:
        print("presets: none")
        return
    for index, preset in enumerate(result.presets):
        print(f"preset_{index}:")
        print_model_embedding_target_preset_result(preset, prefix="  ")


def print_local_model_inference_result(result: LocalModelInferenceInvocationResult) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Model inference: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_model_id: {result.selected_model_id}")
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
    if not result.text_outputs:
        print("output_text: none")
        return
    print("output_text:")
    for text in result.text_outputs:
        print(text)


def print_agent_run_invocation_result(result: AgentRunInvocationResult) -> None:
    state = sanitized_agent_run_invocation_state(result.invocation_state)
    print(f"Branespace home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"Agent run: {state}")
    print(f"reason: {sanitized_agent_run_invocation_reason(state, result.invocation_reason)}")
    print(f"command_name: {sanitized_agent_run_output_value(result.command_name)}")
    print(f"command_origin: {sanitized_agent_run_output_value(result.command_origin)}")
    print(f"initiator_kind: {sanitized_agent_run_output_value(result.initiator_kind)}")
    print(f"initiator_id: {sanitized_agent_run_output_value(result.initiator_id)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(
        "requested_agent_provider_id: "
        f"{sanitized_agent_run_output_value(result.requested_agent_provider_id)}"
    )
    print(
        "requested_model_provider_id: "
        f"{sanitized_agent_run_output_value(result.requested_model_provider_id)}"
    )
    print(f"selected_model_id: {sanitized_agent_run_output_value(result.selected_model_id)}")
    print(
        "agent_run_invocation_id: "
        f"{sanitized_agent_run_output_value(result.agent_run_invocation_id)}"
    )
    print(f"job_id: {sanitized_agent_run_output_value(result.job_id)}")
    print(f"run_id: {sanitized_agent_run_output_value(result.run_id)}")
    print(f"move_id: {sanitized_agent_run_output_value(result.move_id)}")
    print(
        "child_model_invocation_id: "
        f"{sanitized_agent_run_output_value(result.child_model_invocation_id)}"
    )
    print(f"trace_event_id: {sanitized_agent_run_output_value(result.trace_event_id)}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
    if type(result) is MemoryAwareAgentRunInvocationResult:
        print_memory_aware_agent_run_metadata(result)
    if state != "succeeded" or result.response_envelope is None:
        print("output_text: none")
        return
    print("output_text:")
    for text in result.response_envelope.text_outputs:
        print(text)


def print_memory_aware_agent_run_metadata(result: MemoryAwareAgentRunInvocationResult) -> None:
    print(f"execution_profile: {sanitized_agent_run_output_value(result.execution_profile)}")
    print(
        "agent_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.agent_provider_plugin_id)}"
    )
    print(
        "model_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.model_provider_plugin_id)}"
    )
    print(f"binding_schema_id: {sanitized_agent_run_output_value(result.binding_schema_id)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    print(
        "model_authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_schema_id)}"
    )
    print(
        "model_authority_scope_digest: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_digest)}"
    )
    print(
        "runtime_requirement_digest: "
        f"{sanitized_agent_run_output_value(result.runtime_requirement_digest)}"
    )
    print_memory_aware_agent_run_lanes("memory_recall", result.memory_recall_lanes)
    print_memory_aware_agent_run_lanes("memory_observe", result.memory_observe_lanes)


def print_memory_aware_agent_run_lanes(label: str, lanes: Sequence[object]) -> None:
    print(f"{label}_lane_count: {len(lanes)}")
    for position, lane in enumerate(lanes):
        print(f"{label}_lane_{position}_role: {sanitized_agent_run_output_value(lane.role)}")
        print(
            f"{label}_lane_{position}_provider_id: "
            f"{sanitized_agent_run_output_value(lane.provider_id)}"
        )
        print(
            f"{label}_lane_{position}_provider_plugin_id: "
            f"{sanitized_agent_run_output_value(lane.provider_plugin_id)}"
        )
        print(f"{label}_lane_{position}_ordinal: {lane.participant_ordinal}")
        print(f"{label}_lane_{position}_required: {yes_no(lane.participant_required)}")
        print(
            f"{label}_lane_{position}_memory_scope_digest: "
            f"{sanitized_agent_run_output_value(lane.memory_scope_digest)}"
        )
        print(
            f"{label}_lane_{position}_binding_digest: "
            f"{sanitized_agent_run_output_value(lane.binding_digest)}"
        )
        print(
            f"{label}_lane_{position}_authority_scope_digest: "
            f"{sanitized_agent_run_output_value(lane.authority_scope_digest)}"
        )


def print_agent_run_inspection_result(
    result: AgentRunInspectionResult,
    *,
    state: str | None = None,
) -> None:
    resolved_state = state or sanitized_agent_run_inspection_state(result.inspection_state)
    print(f"Branespace home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"Agent run inspection: {resolved_state}")
    print(
        f"reason: {sanitized_agent_run_inspection_reason(resolved_state, result.inspection_reason)}"
    )
    print(f"job_id: {sanitized_agent_run_output_value(result.job_id)}")
    print(
        "agent_run_invocation_id: "
        f"{sanitized_agent_run_output_value(result.agent_run_invocation_id)}"
    )
    print(f"run_id: {sanitized_agent_run_output_value(result.run_id)}")
    print(f"move_id: {sanitized_agent_run_output_value(result.move_id)}")
    print(
        "child_model_invocation_id: "
        f"{sanitized_agent_run_output_value(result.child_model_invocation_id)}"
    )
    print(f"job_state: {sanitized_agent_run_output_value(result.job_state)}")
    print(f"run_state: {sanitized_agent_run_output_value(result.run_state)}")
    print(f"move_state: {sanitized_agent_run_output_value(result.move_state)}")
    print(f"relation_id: {sanitized_agent_run_output_value(result.relation_id)}")
    print(f"outer_trace_event_id: {sanitized_agent_run_output_value(result.outer_trace_event_id)}")
    print(
        "failure_closure_event_id: "
        f"{sanitized_agent_run_output_value(result.failure_closure_event_id)}"
    )
    print(f"validation_error_count: {len(result.errors)}")


def sanitized_agent_run_invocation_state(state: str) -> str:
    if state in {
        "succeeded",
        "command_denied",
        "payload_invalid",
        "unavailable",
        "not_routed",
        "handler_missing",
        "admission_denied",
        "failed",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_agent_run_invocation_reason(state: str, reason: str) -> str:
    safe_reasons = {
        "agent run completed.",
        "agent run command denied.",
        "agent run request payload is invalid.",
        "agent run home is unavailable.",
        "agent run binding is unavailable.",
        "agent run handler is unavailable.",
        "exact agent run authority is required.",
        "agent run lifecycle initialization failed.",
        "agent_lifecycle_invalid",
        "agent run durable outcome is unknown.",
        "agent run terminalization is unavailable.",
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
        "memory_aware_context_invalid",
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
        "memory_selection_provenance_invalid",
    }
    if reason in safe_reasons:
        return reason
    return {
        "succeeded": "agent run completed.",
        "command_denied": "agent run command denied.",
        "payload_invalid": "agent run request payload is invalid.",
        "unavailable": "agent run is unavailable.",
        "not_routed": "agent run binding is unavailable.",
        "handler_missing": "agent run handler is unavailable.",
        "admission_denied": "exact agent run authority is required.",
        "failed": "agent run failed.",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }[state]


def sanitized_agent_run_inspection_state(state: str) -> str:
    if state in {"interrupted", "completed", "failed", "invalid", "unavailable"}:
        return state
    return "invalid"


def sanitized_agent_run_inspection_reason(state: str, reason: str) -> str:
    safe_reasons = {
        "agent run has a canonical interrupted running state.",
        "agent run completed with canonical durable facts.",
        "database_missing",
        "database_unavailable",
        "database_incompatible",
        "agent_lifecycle_invalid",
        "agent_run_facts_unavailable",
        "bound_model_provenance_invalid",
        "bound_model_cardinality_violated",
        "bound_model_not_attempted",
        "bound_model_authority_denied",
        "bound_model_request_invalid",
        "bound_model_unavailable",
        "bound_model_response_invalid",
        "bound_model_failed",
        "agent_authority_denied",
        "agent_provider_failed",
        "agent_provider_result_invalid",
        "agent_terminal_provenance_failed",
        "agent_terminalization_failed",
        "memory_aware_context_invalid",
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
        "memory_selection_provenance_invalid",
    }
    if reason in safe_reasons:
        return reason
    return {
        "interrupted": "agent_run_interrupted",
        "completed": "agent_run_completed",
        "failed": "agent_run_failed",
        "invalid": "agent_lifecycle_invalid",
        "unavailable": "agent_run_facts_unavailable",
    }[state]


def sanitized_agent_run_output_value(value: object | None) -> str:
    if value is None:
        return "none"
    rendered = str(value)
    if not rendered or rendered != rendered.strip() or not rendered.isprintable():
        return "invalid"
    return rendered


def print_agent_run_authority_command_result(
    result: AgentRunAuthorityCommandResult,
) -> None:
    operation = result.operation if result.operation in {"grant", "revoke"} else "unknown"
    status = result.status if result.status in {"active", "revoked"} else "unavailable"
    command_name = {
        "grant": AGENT_RUN_AUTHORITY_GRANT_COMMAND,
        "revoke": AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    }.get(operation, "unknown")
    print(f"Agent run authority {operation}: {status}")
    print(f"command_name: {command_name}")
    print(f"command_origin: {LOCAL_CLI_COMMAND_ORIGIN}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"agent_provider_id: {sanitized_agent_run_output_value(result.agent_provider_id)}")
    print(
        "agent_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.agent_provider_plugin_id)}"
    )
    print(f"model_provider_id: {sanitized_agent_run_output_value(result.model_provider_id)}")
    print(
        "model_provider_plugin_id: "
        f"{sanitized_agent_run_output_value(result.model_provider_plugin_id)}"
    )
    print(f"selected_model_id: {sanitized_agent_run_output_value(result.selected_model_id)}")
    print(f"execution_profile: {sanitized_agent_run_output_value(result.execution_profile)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    print(
        "model_authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_schema_id)}"
    )
    print(
        "model_authority_scope_digest: "
        f"{sanitized_agent_run_output_value(result.model_authority_scope_digest)}"
    )
    if operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_memory_aware_agent_run_authority_result(
    result: MemoryOperationAuthorityCommandResult,
) -> None:
    operation = result.operation if result.operation in {"grant", "revoke"} else "unknown"
    status = result.status if result.status in {"active", "revoked"} else "unavailable"
    command_name = {
        "grant": MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
        "revoke": MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
    }.get(operation, "unknown")
    print(f"Memory-aware agent lane authority {operation}: {status}")
    print(f"command_name: {command_name}")
    print(f"command_origin: {LOCAL_CLI_COMMAND_ORIGIN}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"provider_id: {sanitized_agent_run_output_value(result.provider_id)}")
    print(f"provider_plugin_id: {sanitized_agent_run_output_value(result.provider_plugin_id)}")
    print(f"participant_ordinal: {result.participant_ordinal}")
    print(f"participant_required: {yes_no(result.participant_required)}")
    print(f"binding_schema_id: {sanitized_agent_run_output_value(result.binding_schema_id)}")
    print(f"binding_digest: {sanitized_agent_run_output_value(result.binding_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    if operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_inference_authority_command_result(
    result: ModelInferenceAuthorityCommandResult,
) -> None:
    print(f"Model authority {result.operation}: {result.status}")
    print(f"app_home: {result.app_home or 'none'}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability_name: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"provider_id: {result.provider_id}")
    print(f"provider_plugin_id: {result.provider_plugin_id}")
    print(f"provider_class: {result.provider_class}")
    print(f"model_id: {result.model_id}")
    print(f"data_egress_class: {result.data_egress_class}")
    print(f"connection_type_id: {result.connection_type_id or 'none'}")
    print(f"authority_scope_schema_id: {result.authority_scope_schema_id}")
    print(f"authority_scope_digest: {result.authority_scope_digest}")
    if result.operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif result.operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_embedding_authority_command_result(
    result: ModelEmbeddingAuthorityCommandResult,
) -> None:
    print(f"Model embedding authority {result.operation}: {result.status}")
    print(f"app_home: {sanitized_agent_run_output_value(result.app_home)}")
    print(f"caller_plugin_id: {sanitized_agent_run_output_value(result.caller_plugin_id)}")
    print(f"capability_name: {sanitized_agent_run_output_value(result.capability_name)}")
    print(f"risk_class: {sanitized_agent_run_output_value(result.risk_class)}")
    print(f"provider_id: {sanitized_agent_run_output_value(result.provider_id)}")
    print(f"provider_plugin_id: {sanitized_agent_run_output_value(result.provider_plugin_id)}")
    print(f"provider_class: {sanitized_agent_run_output_value(result.provider_class)}")
    print(f"model_id: {sanitized_agent_run_output_value(result.model_id)}")
    print(f"data_egress_class: {sanitized_agent_run_output_value(result.data_egress_class)}")
    print(f"connection_type_id: {sanitized_agent_run_output_value(result.connection_type_id)}")
    print(
        f"vector_space_schema_id: {sanitized_agent_run_output_value(result.vector_space_schema_id)}"
    )
    print(f"vector_space_digest: {sanitized_agent_run_output_value(result.vector_space_digest)}")
    print(
        "authority_scope_schema_id: "
        f"{sanitized_agent_run_output_value(result.authority_scope_schema_id)}"
    )
    print(
        f"authority_scope_digest: {sanitized_agent_run_output_value(result.authority_scope_digest)}"
    )
    if result.operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    elif result.operation == "revoke":
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")


def print_model_provider_options_result(result: ModelProviderOptionsResult) -> None:
    options: list[dict[str, object]] = []
    for option in result.options:
        vector_space = option.vector_space
        options.append(
            {
                "availability": option.availability,
                "model_id": option.model_id,
                "vector_space": (
                    None
                    if vector_space is None
                    else {
                        "digest": vector_space.digest,
                        "payload": to_json_compatible(vector_space.payload),
                    }
                ),
            }
        )
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "state": result.state,
                "reason": result.reason,
                "requested_provider_id": result.requested_provider_id,
                "provider_id": result.provider_id,
                "provider_plugin_id": result.provider_plugin_id,
                "capability_name": result.capability_name,
                "provider_class": result.provider_class,
                "data_egress_class": result.data_egress_class,
                "connection_type_id": result.connection_type_id,
                "provider_artifact_digest": result.provider_artifact_digest,
                "options": options,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_provider_account_catalog_result(
    result: ModelProviderAccountCatalogResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "state": result.state,
                "reason": result.reason,
                "requested_provider_id": result.requested_provider_id,
                "provider_id": result.provider_id,
                "provider_plugin_id": result.provider_plugin_id,
                "capability_name": result.capability_name,
                "provider_class": result.provider_class,
                "data_egress_class": result.data_egress_class,
                "connection_type_id": result.connection_type_id,
                "provider_artifact_digest": result.provider_artifact_digest,
                "models": [
                    {
                        "model_id": model.model_id,
                        "classification": model.classification,
                        "owned_by": model.owned_by,
                        "created_at": model.created_at,
                    }
                    for model in result.models
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
