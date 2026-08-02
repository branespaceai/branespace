"""Strict-readback projection of one sequential execution into a start result.

This transport-neutral boundary releases transient output only after one fresh
metadata-only inspection proves the exact terminal lifecycle returned by the
foreground coordinator.  CLI and HTTP may therefore share the same output
release rule without importing either surface.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
)
from branespace.app.services.agent_runs.sequential.sqlite_inspection import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
)


def project_sequential_execution_start_result(
    *,
    app_home: Path,
    challenge_id: str,
    invocation_id: str,
    memory_mode: str,
    execution: SequentialAgentRunExecutionResult,
) -> AgentRunSequentialCommandResult:
    """Project one exact foreground result after a fresh strict inspection."""

    if (
        not isinstance(app_home, Path)
        or type(challenge_id) is not str
        or type(invocation_id) is not str
        or memory_mode not in {"disabled", "bound"}
        or type(execution) is not SequentialAgentRunExecutionResult
    ):
        raise TypeError("Sequential agent Run execution projection is invalid.")
    inspection = SequentialAgentRunInspector(
        SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
    ).inspect(job_id=execution.job_id, after_sequence=0, page_limit=1)
    record = _correlated_inspection_record(
        inspection,
        expected_invocation_id=invocation_id,
        expected_memory_mode=memory_mode,
        execution=execution,
    )
    if record is None:
        state = (
            AgentRunSequentialCommandResultState.UNAVAILABLE
            if execution.state == "unavailable"
            else AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN
        )
        return _lifecycle_absent_result(state=state)
    identity = {
        "challenge_id": challenge_id,
        "invocation_id": invocation_id,
        "job_id": execution.job_id,
        "run_id": execution.run_id,
        "delegation_id": record["delegation_id"],
    }

    if not _execution_matches_fresh_inspection(
        inspection=inspection,
        execution=execution,
        observation_lane_state=record["observation_lane_state"],
    ):
        return _command_result(
            state=AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            lifecycle_present=True,
            challenge_id=identity["challenge_id"],
            invocation_id=identity["invocation_id"],
            job_id=identity["job_id"],
            run_id=identity["run_id"],
            delegation_id=identity["delegation_id"],
            reason_code="outcome_unknown",
            resource_quarantined=record["resource_quarantined"],
            response=None,
            observation_lane_state=record["observation_lane_state"],
        )

    state = AgentRunSequentialCommandResultState(execution.state)
    reason_code = (
        None
        if state is AgentRunSequentialCommandResultState.SUCCEEDED
        else (
            state.value
            if state
            in {
                AgentRunSequentialCommandResultState.UNAVAILABLE,
                AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            }
            else execution.reason_code
        )
    )
    response = (
        execution.response if state is AgentRunSequentialCommandResultState.SUCCEEDED else None
    )
    try:
        return _command_result(
            state=state,
            lifecycle_present=True,
            challenge_id=identity["challenge_id"],
            invocation_id=identity["invocation_id"],
            job_id=identity["job_id"],
            run_id=identity["run_id"],
            delegation_id=identity["delegation_id"],
            reason_code=reason_code,
            resource_quarantined=record["resource_quarantined"],
            response=response,
            observation_lane_state=record["observation_lane_state"],
        )
    except TypeError, ValueError:
        return _command_result(
            state=AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            lifecycle_present=True,
            challenge_id=identity["challenge_id"],
            invocation_id=identity["invocation_id"],
            job_id=identity["job_id"],
            run_id=identity["run_id"],
            delegation_id=identity["delegation_id"],
            reason_code="outcome_unknown",
            resource_quarantined=record["resource_quarantined"],
            response=None,
            observation_lane_state=record["observation_lane_state"],
        )


def _correlated_inspection_record(
    inspection: SequentialAgentRunInspection,
    *,
    expected_invocation_id: str,
    expected_memory_mode: str,
    execution: SequentialAgentRunExecutionResult,
) -> Mapping[str, Any] | None:
    if type(inspection) is not SequentialAgentRunInspection or inspection.record is None:
        return None
    record = inspection.record
    expected = {
        "invocation_id": expected_invocation_id,
        "job_id": execution.job_id,
        "run_id": execution.run_id,
        "memory_mode": expected_memory_mode,
    }
    if any(record.get(field_name) != value for field_name, value in expected.items()):
        raise RuntimeError("Sequential agent Run inspection identity is inconsistent.")
    if (
        type(record.get("delegation_id")) is not str
        or type(record.get("resource_quarantined")) is not bool
        or type(record.get("observation_lane_state")) is not str
    ):
        raise RuntimeError("Sequential agent Run inspection metadata is inconsistent.")
    return record


def _execution_matches_fresh_inspection(
    *,
    inspection: SequentialAgentRunInspection,
    execution: SequentialAgentRunExecutionResult,
    observation_lane_state: str,
) -> bool:
    expected_classification = {
        "succeeded": "completed",
        "failed": "failed",
        "cancelled": "cancelled",
    }.get(execution.state)
    if expected_classification is None:
        return True
    if inspection.classification != expected_classification or observation_lane_state not in {
        "disabled",
        "succeeded",
        "failed",
        "outcome_unknown",
    }:
        return False
    expected_reason = None if execution.state == "succeeded" else execution.reason_code
    return inspection.reason_code == expected_reason


def _lifecycle_absent_result(
    *,
    state: AgentRunSequentialCommandResultState,
) -> AgentRunSequentialCommandResult:
    if state not in {
        AgentRunSequentialCommandResultState.UNAVAILABLE,
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
    }:
        raise RuntimeError("Sequential agent Run pre-lifecycle result is unavailable.")
    return _command_result(
        state=state,
        lifecycle_present=False,
        challenge_id=None,
        invocation_id=None,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code=state.value,
        resource_quarantined=False,
        response=None,
        observation_lane_state=None,
    )


def _command_result(
    *,
    state: AgentRunSequentialCommandResultState,
    lifecycle_present: bool,
    challenge_id: str | None,
    invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    delegation_id: str | None,
    reason_code: str | None,
    resource_quarantined: bool,
    response: Any,
    observation_lane_state: str | None,
) -> AgentRunSequentialCommandResult:
    parsed = parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": state.value,
            "lifecycle_present": lifecycle_present,
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "delegation_id": delegation_id,
            "reason_code": reason_code,
            "duplicate_state": None,
            "resource_quarantined": resource_quarantined,
            "response": response,
            "observation_lane_state": observation_lane_state,
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )
    return revalidate_agent_run_sequential_command_result(parsed)


__all__ = ("project_sequential_execution_start_result",)
