from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.server.features.agents.agent_run_composition_presets.composition import (
    AppAgentRunCompositionPresetEndpoint,
)
from branespace.app.server.features.agents.agent_runs.debugger import AppAgentDebuggerEndpoint
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    compose_preset_endpoints,
)
from branespace.app.services.agents.runs.core import (
    AgentRunModelAuthorityOutcomeUnknown,
    AgentRunModelAuthorityRejected,
    AgentRunModelAuthorityResult,
    AgentRunModelAuthorityUnavailable,
    grant_agent_run_model_authority,
    inspect_agent_run_model_authority,
    revoke_agent_run_model_authority,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySourceReader,
)
from branespace.app.services.agents.runs.memory_aware import (
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleUpdatePaused,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.governance.local_access.http_agent_runs import (
    LocalHttpAgentRunResult,
    invoke_agent_run_from_local_http,
)
from branespace.app.services.governance.local_access.http_memory_aware_agent_runs import (
    LocalHttpMemoryAwareAgentRunLaneResult,
    LocalHttpMemoryAwareAgentRunResult,
    invoke_memory_aware_agent_run_from_local_http,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EXECUTION_PROFILE
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandAdmissionPaused,
    AgentRunCommandProjection,
    AgentRunModelAuthorityEndpointOutcomeUnknown,
    AgentRunModelAuthorityEndpointRejected,
    AgentRunModelAuthorityEndpointUnavailable,
    AgentRunModelAuthorityGrantProjection,
    AgentRunModelAuthorityProjection,
    MemoryAwareAgentRunCommandProjection,
    MemoryAwareAgentRunLaneProjection,
    MemoryAwareAgentRunSelection,
)

LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"


def compose_agent_run_metadata_endpoints(
    app_home,
    plugin_source_roots,
    mounted_runtime,
    *,
    computer_process_gates,
    storage_provider,
    expected_history,
    presenter_registry=None,
    shell_origin=None,
    activity_hub=None,
    lifecycle_admission=None,
    model_input_capture=None,
    sequential_storage_context,
):
    """Assemble Profile, model-authority and durable inspection endpoints together."""
    if (
        storage_provider is None
        or sequential_storage_context is None
        or sequential_storage_context.provider is not storage_provider
    ):
        raise ValueError("Agent Run endpoints require one composed storage provider.")
    presets, tool_presets = compose_preset_endpoints(
        app_home,
        plugin_source_roots,
        mounted_runtime,
        presenter_registry=presenter_registry,
        shell_origin=shell_origin,
        storage_context=sequential_storage_context,
        expected_history=expected_history,
    )
    return {
        "agent_run_model_authority_endpoint": AppAgentRunModelAuthorityEndpoint(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime,
        ),
        "agent_run_composition_preset_endpoint": AppAgentRunCompositionPresetEndpoint(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime,
        ),
        "sequential_agent_run_composition_preset_endpoint": presets,
        "function_tool_preset_endpoint": tool_presets,
        "remote_tool_endpoint": tool_presets.remote_tools,
        "function_tool_inspection_endpoint": AppFunctionToolInspectionEndpoint(
            app_home=app_home,
            storage_provider=sequential_storage_context.provider,
            expected_history=expected_history,
        ),
        "agent_debugger_endpoint": AppAgentDebuggerEndpoint(
            app_home=app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            capture_store=model_input_capture,
            presenter_registry=presenter_registry,
            shell_origin=shell_origin,
            mounted_runtime=mounted_runtime,
        ),
        "function_tool_web_endpoint": AppFunctionToolWebEndpoint(
            app_home=app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            remote_catalog=None
            if tool_presets.remote_tools is None
            else tool_presets.remote_tools.catalog,
            presenter_registry=presenter_registry,
            shell_origin=shell_origin,
            computer_process_gates=computer_process_gates,
            activity_hub=activity_hub,
            lifecycle_admission=lifecycle_admission,
            model_input_capture=model_input_capture,
        ),
    }


class AppAgentRunCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime,
        lifecycle_admission: PluginLifecycleAdmission | None = None,
        storage_provider,
    ) -> None:
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission()
        if storage_provider is None:
            raise ValueError("Agent Run composition requires selected storage.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def contextual_materialization_authority(self, *, claimed):
        from branespace.app.services.agents.sessions.context.artifact_authority import (
            contextual_materialization_authority,
        )

        return contextual_materialization_authority(
            home=self._app_home,
            runtime_snapshot=self._runtime_loading_result,
            claimed=claimed,
        )

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        agent_provider_id: str,
        model_provider_id: str,
        model_id: str,
        request_payload: Mapping[str, Any],
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    ) -> AgentRunCommandProjection:
        try:
            return agent_run_command_projection_from_result(
                self._lifecycle_admission.run_agent(
                    invoke_agent_run_from_local_http,
                    home=self._app_home,
                    storage_provider=self._storage_provider,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    agent_provider_id=agent_provider_id,
                    model_provider_id=model_provider_id,
                    model_id=model_id,
                    request_payload=request_payload,
                    plugin_source_roots=self._plugin_source_roots,
                    runtime_loading_result=current_runtime_loading_result(
                        self._runtime_loading_result
                    ),
                    activity_sink=activity_sink,
                    execution_profile=execution_profile,
                    conversation_history_source=conversation_history_source,
                )
            )
        except PluginLifecycleUpdatePaused:
            raise AgentRunCommandAdmissionPaused() from None


def agent_run_command_projection_from_result(
    result: LocalHttpAgentRunResult,
) -> AgentRunCommandProjection:
    return AgentRunCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        initiator_kind=result.initiator_kind,
        initiator_id=result.initiator_id,
        capability_name=result.capability_name,
        requested_agent_provider_id=result.requested_agent_provider_id,
        requested_model_provider_id=result.requested_model_provider_id,
        selected_model_id=result.selected_model_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        agent_run_invocation_id=result.agent_run_invocation_id,
        job_id=result.job_id,
        run_id=result.run_id,
        move_id=result.move_id,
        child_model_invocation_id=result.child_model_invocation_id,
        model_invocation_terminal_event_id=result.model_invocation_terminal_event_id,
        model_input_message_ids=result.model_input_message_ids,
        response_payload=result.response_payload,
        trace_event_id=result.trace_event_id,
        trace_event_sequence=result.trace_event_sequence,
    )


class AppAgentRunModelAuthorityEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path] = (),
        runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
        storage_provider,
    ) -> None:
        if storage_provider is None:
            raise ValueError("Agent Run composition requires selected storage.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_snapshot = runtime_snapshot

    def inspect(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection:
        if grant_kind is not None:
            raise AgentRunModelAuthorityEndpointRejected(
                "Exact model authorization selection was rejected."
            )
        return self._run(
            inspect_agent_run_model_authority,
            agent_provider_id=agent_provider_id,
            expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
            model_provider_id=model_provider_id,
            expected_model_provider_plugin_id=expected_model_provider_plugin_id,
            model_id=model_id,
            execution_profile=execution_profile,
            conversation_authority_agent_provider_id=(conversation_authority_agent_provider_id),
            expected_conversation_authority_agent_provider_plugin_id=(
                expected_conversation_authority_agent_provider_plugin_id
            ),
            memory_mode=memory_mode,
            memory_plugin_id=memory_plugin_id,
            memory_recall_provider_id=memory_recall_provider_id,
            memory_observe_provider_id=memory_observe_provider_id,
            memory_scope_id=memory_scope_id,
            image_generation_provider_id=image_generation_provider_id,
            image_generation_provider_plugin_id=image_generation_provider_plugin_id,
            image_generation_model_id=image_generation_model_id,
            web_search_provider_id=web_search_provider_id,
            web_search_provider_plugin_id=web_search_provider_plugin_id,
            web_search_model_id=web_search_model_id,
            preset_id=preset_id,
            expected_preset_revision=expected_preset_revision,
            expected_compaction_scope_digest=expected_compaction_scope_digest,
        )

    def grant(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection:
        if grant_kind is not None:
            raise AgentRunModelAuthorityEndpointRejected(
                "Exact model authorization selection was rejected."
            )
        return self._run(
            grant_agent_run_model_authority,
            actor_id=LOCAL_OPERATOR_ACTOR_ID,
            agent_provider_id=agent_provider_id,
            expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
            model_provider_id=model_provider_id,
            expected_model_provider_plugin_id=expected_model_provider_plugin_id,
            model_id=model_id,
            execution_profile=execution_profile,
            conversation_authority_agent_provider_id=(conversation_authority_agent_provider_id),
            expected_conversation_authority_agent_provider_plugin_id=(
                expected_conversation_authority_agent_provider_plugin_id
            ),
            memory_mode=memory_mode,
            memory_plugin_id=memory_plugin_id,
            memory_recall_provider_id=memory_recall_provider_id,
            memory_observe_provider_id=memory_observe_provider_id,
            memory_scope_id=memory_scope_id,
            image_generation_provider_id=image_generation_provider_id,
            image_generation_provider_plugin_id=image_generation_provider_plugin_id,
            image_generation_model_id=image_generation_model_id,
            web_search_provider_id=web_search_provider_id,
            web_search_provider_plugin_id=web_search_provider_plugin_id,
            web_search_model_id=web_search_model_id,
            preset_id=preset_id,
            expected_preset_revision=expected_preset_revision,
            expected_compaction_scope_digest=expected_compaction_scope_digest,
        )

    def revoke(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection:
        return self._run(
            revoke_agent_run_model_authority,
            actor_id=LOCAL_OPERATOR_ACTOR_ID,
            agent_provider_id=agent_provider_id,
            expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
            model_provider_id=model_provider_id,
            expected_model_provider_plugin_id=expected_model_provider_plugin_id,
            model_id=model_id,
            execution_profile=execution_profile,
            conversation_authority_agent_provider_id=(conversation_authority_agent_provider_id),
            expected_conversation_authority_agent_provider_plugin_id=(
                expected_conversation_authority_agent_provider_plugin_id
            ),
            memory_mode=memory_mode,
            memory_plugin_id=memory_plugin_id,
            memory_recall_provider_id=memory_recall_provider_id,
            memory_observe_provider_id=memory_observe_provider_id,
            memory_scope_id=memory_scope_id,
            image_generation_provider_id=image_generation_provider_id,
            image_generation_provider_plugin_id=image_generation_provider_plugin_id,
            image_generation_model_id=image_generation_model_id,
            web_search_provider_id=web_search_provider_id,
            web_search_provider_plugin_id=web_search_provider_plugin_id,
            web_search_model_id=web_search_model_id,
            preset_id=preset_id,
            expected_preset_revision=expected_preset_revision,
            expected_compaction_scope_digest=expected_compaction_scope_digest,
            grant_kind=grant_kind,
        )

    def _run(self, operation, **selection: Any) -> AgentRunModelAuthorityProjection:
        try:
            result = operation(
                home=self._app_home,
                storage_provider=self._storage_provider,
                runtime_snapshot=self._runtime_snapshot,
                plugin_source_roots=self._plugin_source_roots,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                **selection,
            )
        except AgentRunModelAuthorityOutcomeUnknown:
            raise AgentRunModelAuthorityEndpointOutcomeUnknown(
                "Exact model authorization outcome is unknown; inspect before another command."
            ) from None
        except AgentRunModelAuthorityRejected:
            raise AgentRunModelAuthorityEndpointRejected(
                "Exact model authorization selection was rejected."
            ) from None
        except AgentRunModelAuthorityUnavailable:
            raise AgentRunModelAuthorityEndpointUnavailable(
                "Exact model authorization service is unavailable."
            ) from None
        return agent_run_model_authority_projection(result)


def agent_run_model_authority_projection(
    result: AgentRunModelAuthorityResult,
) -> AgentRunModelAuthorityProjection:
    return AgentRunModelAuthorityProjection(
        operation=result.operation,
        state=result.state,
        reason=result.reason,
        agent_provider_id=result.agent_provider_id,
        agent_provider_plugin_id=result.agent_provider_plugin_id,
        model_provider_id=result.model_provider_id,
        model_provider_plugin_id=result.model_provider_plugin_id,
        model_id=result.model_id,
        provider_class=result.provider_class,
        data_egress_class=result.data_egress_class,
        connection_type_id=result.connection_type_id,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        risk_class=result.risk_class,
        execution_profile=result.execution_profile,
        binding_digest=result.binding_digest,
        required_grants=tuple(
            AgentRunModelAuthorityGrantProjection(
                kind=grant.kind,
                state=grant.state,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                provider_id=grant.provider_id,
                provider_plugin_id=grant.provider_plugin_id,
                model_id=grant.model_id,
                provider_class=grant.provider_class,
                data_egress_class=grant.data_egress_class,
                connection_type_id=grant.connection_type_id,
            )
            for grant in result.required_grants
        ),
        conjunction_active=result.conjunction_active,
        already_granted=result.already_granted,
        reactivated=result.reactivated,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


class AppMemoryAwareAgentRunCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider: ConversationStorageProvider,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
        lifecycle_admission: PluginLifecycleAdmission | None = None,
        native_stats_repository: NativeStatsRepository | None = None,
    ) -> None:
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission()
        if storage_provider is None:
            raise TypeError("HTTP commands require a storage provider.")
        self._storage_provider = storage_provider
        self._native_stats_repository = native_stats_repository
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        agent_provider_id: str,
        model_provider_id: str,
        model_id: str,
        memory_recall: tuple[MemoryAwareAgentRunSelection, ...],
        memory_observe: tuple[MemoryAwareAgentRunSelection, ...],
        request_payload: Mapping[str, Any],
    ) -> MemoryAwareAgentRunCommandProjection:
        profile_plan = MemoryAwareAgentRunProfilePlan(
            recall=tuple(
                AgentRunMemoryRecallSelection(
                    provider_id=selection.provider_id,
                    memory_scope_id=selection.memory_scope_id,
                    required=selection.required,
                )
                for selection in memory_recall
            ),
            observe=tuple(
                AgentRunMemoryObserveSelection(
                    provider_id=selection.provider_id,
                    memory_scope_id=selection.memory_scope_id,
                    required=selection.required,
                )
                for selection in memory_observe
            ),
        )
        try:
            return memory_aware_agent_run_projection_from_result(
                self._lifecycle_admission.run_agent(
                    invoke_memory_aware_agent_run_from_local_http,
                    native_stats_repository=self._native_stats_repository,
                    storage_provider=self._storage_provider,
                    home=self._app_home,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    request_payload=request_payload,
                    profile_plan=profile_plan,
                    agent_provider_id=agent_provider_id,
                    model_provider_id=model_provider_id,
                    model_id=model_id,
                    mounted_runtime=self._mounted_runtime,
                    plugin_source_roots=self._plugin_source_roots,
                )
            )
        except PluginLifecycleUpdatePaused:
            raise AgentRunCommandAdmissionPaused() from None


def memory_aware_agent_run_projection_from_result(
    result: LocalHttpMemoryAwareAgentRunResult,
) -> MemoryAwareAgentRunCommandProjection:
    return MemoryAwareAgentRunCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        initiator_kind=result.initiator_kind,
        initiator_id=result.initiator_id,
        capability_name=result.capability_name,
        requested_agent_provider_id=result.requested_agent_provider_id,
        requested_model_provider_id=result.requested_model_provider_id,
        selected_model_id=result.selected_model_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        agent_run_invocation_id=result.agent_run_invocation_id,
        job_id=result.job_id,
        run_id=result.run_id,
        move_id=result.move_id,
        child_model_invocation_id=result.child_model_invocation_id,
        response_payload=result.response_payload,
        trace_event_id=result.trace_event_id,
        trace_event_sequence=result.trace_event_sequence,
        execution_profile=result.execution_profile,
        agent_provider_plugin_id=result.agent_provider_plugin_id,
        model_provider_plugin_id=result.model_provider_plugin_id,
        binding_schema_id=result.binding_schema_id,
        binding_digest=result.binding_digest,
        authority_scope_schema_id=result.authority_scope_schema_id,
        authority_scope_digest=result.authority_scope_digest,
        model_authority_scope_schema_id=result.model_authority_scope_schema_id,
        model_authority_scope_digest=result.model_authority_scope_digest,
        runtime_requirement_digest=result.runtime_requirement_digest,
        memory_recall_lanes=(
            None
            if result.memory_recall_lanes is None
            else tuple(memory_aware_lane_projection(lane) for lane in result.memory_recall_lanes)
        ),
        memory_observe_lanes=(
            None
            if result.memory_observe_lanes is None
            else tuple(memory_aware_lane_projection(lane) for lane in result.memory_observe_lanes)
        ),
    )


def memory_aware_lane_projection(
    lane: LocalHttpMemoryAwareAgentRunLaneResult,
) -> MemoryAwareAgentRunLaneProjection:
    return MemoryAwareAgentRunLaneProjection(
        role=lane.role,
        capability_name=lane.capability_name,
        provider_id=lane.provider_id,
        provider_plugin_id=lane.provider_plugin_id,
        participant_ordinal=lane.participant_ordinal,
        participant_required=lane.participant_required,
        memory_scope_digest=lane.memory_scope_digest,
        binding_schema_id=lane.binding_schema_id,
        binding_digest=lane.binding_digest,
        authority_scope_schema_id=lane.authority_scope_schema_id,
        authority_scope_digest=lane.authority_scope_digest,
    )
