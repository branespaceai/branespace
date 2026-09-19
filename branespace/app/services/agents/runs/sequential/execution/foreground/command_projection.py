"""Strict-readback projection of one sequential execution into a start result.

This transport-neutral boundary releases transient output only after one fresh
metadata-only inspection proves the exact terminal lifecycle returned by the
foreground coordinator.  CLI and HTTP may therefore share the same output
release rule without importing either surface.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialExecutionStrictReadbackEvidence:
    """Private, transient proof of one fresh ADR-123 execution readback."""

    state: str
    lifecycle_present: bool
    invocation_id: str | None
    job_id: str | None
    run_id: str | None
    delegation_id: str | None
    reason_code: str | None
    resource_quarantined: bool
    response: AgentRunSequentialResponse | None = field(default=None, repr=False)
    observation_lane_state: str | None = None

    def __repr__(self) -> str:
        return "<_SequentialExecutionStrictReadbackEvidence redacted>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential execution strict-readback evidence is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential execution strict-readback evidence is nonserializable.")


def project_sequential_execution_start_result(
    *,
    app_home: Path,
    challenge_id: str,
    invocation_id: str,
    memory_mode: str,
    execution: SequentialAgentRunExecutionResult,
) -> AgentRunSequentialCommandResult:
    """Project one exact foreground result after a fresh strict inspection."""

    if type(challenge_id) is not str:
        raise TypeError("Sequential agent Run execution projection is invalid.")
    evidence = _strictly_read_sequential_execution_evidence(
        app_home=app_home,
        invocation_id=invocation_id,
        memory_mode=memory_mode,
        execution=execution,
    )
    if not evidence.lifecycle_present:
        return _lifecycle_absent_result(
            state=AgentRunSequentialCommandResultState(evidence.state),
        )
    state = AgentRunSequentialCommandResultState(evidence.state)
    try:
        return _command_result(
            state=state,
            lifecycle_present=True,
            challenge_id=challenge_id,
            invocation_id=evidence.invocation_id,
            job_id=evidence.job_id,
            run_id=evidence.run_id,
            delegation_id=evidence.delegation_id,
            reason_code=evidence.reason_code,
            resource_quarantined=evidence.resource_quarantined,
            response=(None if evidence.response is None else evidence.response.payload),
            observation_lane_state=evidence.observation_lane_state,
        )
    except TypeError, ValueError:
        return _command_result(
            state=AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            lifecycle_present=True,
            challenge_id=challenge_id,
            invocation_id=evidence.invocation_id,
            job_id=evidence.job_id,
            run_id=evidence.run_id,
            delegation_id=evidence.delegation_id,
            reason_code="outcome_unknown",
            resource_quarantined=evidence.resource_quarantined,
            response=None,
            observation_lane_state=evidence.observation_lane_state,
        )


def _strictly_read_sequential_execution_evidence(
    *,
    app_home: Path,
    invocation_id: str,
    memory_mode: str,
    execution: SequentialAgentRunExecutionResult,
) -> _SequentialExecutionStrictReadbackEvidence:
    """Retain exact transient response custody only after one fresh readback."""

    if (
        not isinstance(app_home, Path)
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
        state = "unavailable" if execution.state == "unavailable" else "outcome_unknown"
        return _SequentialExecutionStrictReadbackEvidence(
            state=state,
            lifecycle_present=False,
            invocation_id=None,
            job_id=None,
            run_id=None,
            delegation_id=None,
            reason_code=state,
            resource_quarantined=False,
            response=None,
            observation_lane_state=None,
        )

    if not _execution_matches_fresh_inspection(
        inspection=inspection,
        execution=execution,
        observation_lane_state=record["observation_lane_state"],
    ):
        return _SequentialExecutionStrictReadbackEvidence(
            state="outcome_unknown",
            lifecycle_present=True,
            invocation_id=invocation_id,
            job_id=execution.job_id,
            run_id=execution.run_id,
            delegation_id=record["delegation_id"],
            reason_code="outcome_unknown",
            resource_quarantined=record["resource_quarantined"],
            response=None,
            observation_lane_state=record["observation_lane_state"],
        )

    state = execution.state
    reason_code = (
        None
        if state == "succeeded"
        else state
        if state in {"unavailable", "outcome_unknown"}
        else execution.reason_code
    )
    try:
        response = (
            _revalidate_transient_response(
                execution.response,
                expected_job_id=execution.job_id,
                expected_run_id=execution.run_id,
            )
            if state == "succeeded"
            else None
        )
    except TypeError, ValueError:
        state = "outcome_unknown"
        reason_code = "outcome_unknown"
        response = None
    return _SequentialExecutionStrictReadbackEvidence(
        state=state,
        lifecycle_present=True,
        invocation_id=invocation_id,
        job_id=execution.job_id,
        run_id=execution.run_id,
        delegation_id=record["delegation_id"],
        reason_code=reason_code,
        resource_quarantined=record["resource_quarantined"],
        response=response,
        observation_lane_state=record["observation_lane_state"],
    )


def _revalidate_transient_response(
    value: Any,
    *,
    expected_job_id: str,
    expected_run_id: str,
) -> AgentRunSequentialResponse:
    response = AgentRunSequentialResponse(value)
    snapshot = AgentRunSequentialResponse(to_json_compatible(response.payload))
    if (
        snapshot != response
        or response.payload["job_id"] != expected_job_id
        or response.payload["run_id"] != expected_run_id
    ):
        raise ValueError("Sequential agent Run response readback is inconsistent.")
    return response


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
