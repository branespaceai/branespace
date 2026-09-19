"""Content-free local.cli projections for selected-v2 production execution."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
    SequentialResponseConstructionRequired,
    project_sequential_response_construction_pre_lifecycle_result,
)
from branespace.app.services.agents.runs.sequential.construction.production.launch_result import (
    _SequentialResponseConstructionProductionLaunchResult,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    revalidate_agent_run_sequential_response_construction_command_result,
)

_WORKER_LAUNCH_UNAVAILABLE = "worker_launch_unavailable"
_WORKER_CUSTODY_UNPROVEN = "worker_custody_unproven"


def _execution_result_from_launch(
    launched: _SequentialResponseConstructionProductionLaunchResult,
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    if launched.state == "failed" and launched.terminalization is not None:
        reason = launched.terminalization.reason_code
    elif launched.state == "unavailable":
        reason = (
            launched.terminalization.reason_code
            if launched.terminalization is not None
            else _WORKER_LAUNCH_UNAVAILABLE
        )
    elif launched.state == "outcome_unknown":
        reason = _WORKER_CUSTODY_UNPROVEN
    else:
        return _worker_custody_unproven(job_id=job_id, run_id=run_id)
    return SequentialAgentRunExecutionResult(
        state=launched.state,
        reason_code=reason,
        job_id=job_id,
        run_id=run_id,
        terminalization=_content_free_terminalization(launched.terminalization),
        observation=launched.observation,
    )


def _content_free_terminalization(
    value: SequentialTerminalizationResult | None,
) -> SequentialTerminalizationResult | None:
    if value is None:
        return None
    if type(value) is not SequentialTerminalizationResult:
        raise TypeError("selected v2 local.cli sequential production execution is unavailable.")
    return SequentialTerminalizationResult(
        state=value.state,
        reason_code=value.reason_code,
        response=None,
        terminal_event_id=value.terminal_event_id,
        delegation_revision=value.delegation_revision,
    )


def _worker_custody_unproven(*, job_id: str, run_id: str) -> SequentialAgentRunExecutionResult:
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code=_WORKER_CUSTODY_UNPROVEN,
        job_id=job_id,
        run_id=run_id,
    )


def _preconstruction_outcome_unknown() -> AgentRunSequentialResponseConstructionCommandResult:
    return project_sequential_response_construction_pre_lifecycle_result(
        state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
    )


def _withheld_after_strict_success(
    required: SequentialResponseConstructionRequired,
) -> AgentRunSequentialResponseConstructionCommandResult:
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
        schema_version=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
        state=AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
        lifecycle_present=True,
        challenge_id=required.challenge_id,
        invocation_id=required.invocation_id,
        job_id=required.job_id,
        run_id=required.run_id,
        delegation_id=required.delegation_id,
        reason_code="disclosure_withheld",
        duplicate_state=None,
        resource_quarantined=required.resource_quarantined,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.WITHHELD,
        disclosure=None,
        observation_lane_state=required.observation_lane_state,
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


def _cleanup_outcome_unknown(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> AgentRunSequentialResponseConstructionCommandResult:
    if type(value) is not AgentRunSequentialResponseConstructionCommandResult:
        raise TypeError(
            "selected v2 local.cli sequential production execution is unavailable."
        ) from None
    if not value.lifecycle_present:
        return _preconstruction_outcome_unknown()
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=value.schema_id,
        schema_version=value.schema_version,
        state=AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        lifecycle_present=True,
        challenge_id=value.challenge_id,
        invocation_id=value.invocation_id,
        job_id=value.job_id,
        run_id=value.run_id,
        delegation_id=value.delegation_id,
        reason_code="outcome_unknown",
        duplicate_state=None,
        resource_quarantined=value.resource_quarantined,
        disclosure_disposition=AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        disclosure=None,
        observation_lane_state=value.observation_lane_state,
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


def _mark_resource_quarantined(
    value: AgentRunSequentialResponseConstructionCommandResult,
) -> AgentRunSequentialResponseConstructionCommandResult:
    result = AgentRunSequentialResponseConstructionCommandResult(
        schema_id=value.schema_id,
        schema_version=value.schema_version,
        state=value.state,
        lifecycle_present=value.lifecycle_present,
        challenge_id=value.challenge_id,
        invocation_id=value.invocation_id,
        job_id=value.job_id,
        run_id=value.run_id,
        delegation_id=value.delegation_id,
        reason_code=value.reason_code,
        duplicate_state=value.duplicate_state,
        resource_quarantined=True,
        disclosure_disposition=value.disclosure_disposition,
        disclosure=None,
        observation_lane_state=value.observation_lane_state,
    )
    return revalidate_agent_run_sequential_response_construction_command_result(result)


__all__: tuple[str, ...] = ()
