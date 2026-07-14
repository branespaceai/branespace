from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.local_http_agent_runs import (
    LocalHttpAgentRunResult,
    invoke_agent_run_from_local_http,
)
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.surfaces.http.contracts.agent_runs import AgentRunCommandProjection


class AppAgentRunCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        agent_provider_id: str,
        model_provider_id: str,
        model_id: str,
        request_payload: Mapping[str, Any],
    ) -> AgentRunCommandProjection:
        return agent_run_command_projection_from_result(
            invoke_agent_run_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                request_payload=request_payload,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=self._runtime_loading_result,
            )
        )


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
        response_payload=result.response_payload,
        trace_event_id=result.trace_event_id,
        trace_event_sequence=result.trace_event_sequence,
    )
