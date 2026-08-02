from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.agent_runs.sequential import execution_command_projection as subject
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000101"
INVOCATION_ID = "00000000-0000-4000-8000-000000000102"
JOB_ID = "00000000-0000-4000-8000-000000000103"
RUN_ID = "00000000-0000-4000-8000-000000000104"
DELEGATION_ID = "00000000-0000-4000-8000-000000000105"
FINAL_MOVE_ID = "00000000-0000-4000-8000-000000000106"


class SequentialExecutionCommandProjectionTests(unittest.TestCase):
    def test_exact_terminal_readback_releases_transient_success_output(self) -> None:
        output = {
            "schema_id": "agent.run.sequential.response.v1",
            "schema_version": 1,
            "job_id": JOB_ID,
            "run_id": RUN_ID,
            "move_count": 1,
            "final_move_id": FINAL_MOVE_ID,
            "output": [{"type": "text", "text": "transient result"}],
        }
        result = self._project(
            execution=_execution(state="succeeded", reason_code="succeeded", response=output),
            inspection=_inspection(classification="completed", reason_code=None),
        )

        self.assertEqual(result.state, AgentRunSequentialCommandResultState.SUCCEEDED)
        self.assertEqual(result.to_payload()["response"], output)
        self.assertEqual(result.delegation_id, DELEGATION_ID)

    def test_mismatched_terminal_readback_withholds_transient_output(self) -> None:
        output = {
            "schema_id": "agent.run.sequential.response.v1",
            "schema_version": 1,
            "job_id": JOB_ID,
            "run_id": RUN_ID,
            "move_count": 1,
            "final_move_id": FINAL_MOVE_ID,
            "output": [{"type": "text", "text": "must not escape"}],
        }
        result = self._project(
            execution=_execution(state="succeeded", reason_code="succeeded", response=output),
            inspection=_inspection(classification="running", reason_code="run_in_progress"),
        )

        self.assertEqual(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertTrue(result.lifecycle_present)
        self.assertIsNone(result.response)

    def test_unavailable_readback_does_not_invent_lifecycle_identity(self) -> None:
        result = self._project(
            execution=_execution(state="unavailable", reason_code="worker_launch_unavailable"),
            inspection=_inspection(
                classification="unavailable",
                reason_code="inspection_unavailable",
                record=None,
            ),
        )

        self.assertEqual(result.state, AgentRunSequentialCommandResultState.UNAVAILABLE)
        self.assertFalse(result.lifecycle_present)
        self.assertIsNone(result.job_id)
        self.assertIsNone(result.response)

    def test_identity_drift_fails_closed(self) -> None:
        record = _record()
        record["invocation_id"] = "00000000-0000-4000-8000-000000000999"

        with self.assertRaisesRegex(RuntimeError, "identity is inconsistent"):
            self._project(
                execution=_execution(
                    state="outcome_unknown",
                    reason_code="worker_custody_unproven",
                ),
                inspection=_inspection(
                    classification="outcome_unknown",
                    reason_code="worker_custody_unproven",
                    record=record,
                ),
            )

    def _project(
        self,
        *,
        execution: SequentialAgentRunExecutionResult,
        inspection: SequentialAgentRunInspection,
    ):
        inspector = Mock()
        inspector.inspect.return_value = inspection
        with (
            patch.object(subject, "SQLiteSequentialInspectionSnapshotReader"),
            patch.object(subject, "SequentialAgentRunInspector", return_value=inspector),
        ):
            return subject.project_sequential_execution_start_result(
                app_home=Path("/tmp/brane"),
                challenge_id=CHALLENGE_ID,
                invocation_id=INVOCATION_ID,
                memory_mode="disabled",
                execution=execution,
            )


def _execution(
    *,
    state: str,
    reason_code: str,
    response: dict[str, object] | None = None,
) -> SequentialAgentRunExecutionResult:
    value = object.__new__(SequentialAgentRunExecutionResult)
    object.__setattr__(value, "state", state)
    object.__setattr__(value, "reason_code", reason_code)
    object.__setattr__(value, "job_id", JOB_ID)
    object.__setattr__(value, "run_id", RUN_ID)
    object.__setattr__(value, "response", response)
    object.__setattr__(value, "terminalization", None)
    object.__setattr__(value, "observation", None)
    object.__setattr__(value, "_cancellation_continuation", None)
    return value


def _inspection(
    *,
    classification: str,
    reason_code: str | None,
    record: dict[str, object] | None = None,
) -> SequentialAgentRunInspection:
    value = object.__new__(SequentialAgentRunInspection)
    object.__setattr__(value, "classification", classification)
    object.__setattr__(value, "reason_code", reason_code)
    object.__setattr__(value, "record", _record() if record is None else record)
    if classification == "unavailable":
        object.__setattr__(value, "record", None)
    return value


def _record() -> dict[str, object]:
    return {
        "invocation_id": INVOCATION_ID,
        "job_id": JOB_ID,
        "run_id": RUN_ID,
        "delegation_id": DELEGATION_ID,
        "memory_mode": "disabled",
        "resource_quarantined": False,
        "observation_lane_state": "disabled",
    }


if __name__ == "__main__":
    unittest.main()
