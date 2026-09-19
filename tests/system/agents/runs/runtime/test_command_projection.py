from __future__ import annotations

import pickle
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground import (
    command_projection as subject,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

CHALLENGE_ID = "00000000-0000-4000-8000-000000000101"
INVOCATION_ID = "00000000-0000-4000-8000-000000000102"
JOB_ID = "00000000-0000-4000-8000-000000000103"
RUN_ID = "00000000-0000-4000-8000-000000000104"
DELEGATION_ID = "00000000-0000-4000-8000-000000000105"
FINAL_MOVE_ID = "00000000-0000-4000-8000-000000000106"


class SequentialExecutionCommandProjectionTests(unittest.TestCase):
    def test_private_strict_readback_evidence_retains_only_exact_transient_response(
        self,
    ) -> None:
        output = _response("private transient result")

        evidence = self._read_evidence(
            execution=_execution(state="succeeded", reason_code="succeeded", response=output),
            inspection=_inspection(classification="completed", reason_code=None),
        )

        self.assertIs(type(evidence), subject._SequentialExecutionStrictReadbackEvidence)
        self.assertTrue(evidence.lifecycle_present)
        self.assertIs(type(evidence.response), AgentRunSequentialResponse)
        self.assertEqual(evidence.response.payload, output)
        self.assertEqual(repr(evidence), "<_SequentialExecutionStrictReadbackEvidence redacted>")
        self.assertNotIn("private transient result", repr(evidence))
        with self.assertRaisesRegex(TypeError, "evidence is nonserializable"):
            pickle.dumps(evidence)

    def test_exact_terminal_readback_releases_transient_success_output(self) -> None:
        output = _response("transient result")
        result = self._project(
            execution=_execution(state="succeeded", reason_code="succeeded", response=output),
            inspection=_inspection(classification="completed", reason_code=None),
        )

        self.assertEqual(result.state, AgentRunSequentialCommandResultState.SUCCEEDED)
        self.assertEqual(result.to_payload()["response"], output)
        self.assertEqual(result.delegation_id, DELEGATION_ID)

    def test_mismatched_terminal_readback_withholds_transient_output(self) -> None:
        output = _response("must not escape")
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

    def test_missing_success_readback_is_lifecycle_absent_outcome_unknown(self) -> None:
        result = self._project(
            execution=_execution(
                state="succeeded",
                reason_code="succeeded",
                response=_response("must remain private"),
            ),
            inspection=_inspection(
                classification="unavailable",
                reason_code="inspection_unavailable",
                record=None,
            ),
        )

        self.assertEqual(result.state, AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN)
        self.assertFalse(result.lifecycle_present)
        self.assertIsNone(result.response)

    def test_invalid_transient_response_becomes_exact_lifecycle_unknown(self) -> None:
        output = _response("must remain private")
        output["job_id"] = "00000000-0000-4000-8000-000000000999"

        result = self._project(
            execution=_execution(state="succeeded", reason_code="succeeded", response=output),
            inspection=_inspection(classification="completed", reason_code=None),
        )

        self.assertEqual(
            result.to_payload(),
            _expected_v1_payload(
                state="outcome_unknown",
                reason_code="outcome_unknown",
            ),
        )

    def test_v1_payload_and_canonical_bytes_remain_exact_for_all_readback_branches(
        self,
    ) -> None:
        response = _response("byte-exact transient result")
        cases = (
            (
                "success",
                _execution(state="succeeded", reason_code="succeeded", response=response),
                _inspection(classification="completed", reason_code=None),
                _expected_v1_payload(
                    state="succeeded",
                    reason_code=None,
                    response=response,
                ),
                "fd920ff60d9c40485093a583a5ad8138e40b7b3d13d92a750db89390fc3a125c",
            ),
            (
                "failure",
                _execution(state="failed", reason_code="worker_failed"),
                _inspection(classification="failed", reason_code="worker_failed"),
                _expected_v1_payload(state="failed", reason_code="worker_failed"),
                "e561d6baec5606b7349ec09b67c68ef271587934508b7aaf719c9965487e507a",
            ),
            (
                "cancellation",
                _execution(state="cancelled", reason_code="operator_cancelled"),
                _inspection(classification="cancelled", reason_code="operator_cancelled"),
                _expected_v1_payload(
                    state="cancelled",
                    reason_code="operator_cancelled",
                ),
                "73a7b55792f3fcc83d53d1897e47b885135216db653861e2e2fbbae992a57060",
            ),
            (
                "unavailable",
                _execution(state="unavailable", reason_code="worker_launch_unavailable"),
                _inspection(
                    classification="unavailable",
                    reason_code="inspection_unavailable",
                    record=None,
                ),
                _expected_v1_payload(
                    state="unavailable",
                    reason_code="unavailable",
                    lifecycle_present=False,
                ),
                "083d6569648be754f2a9abd7a1d42544e6c1350cecf766fe1685813d98cc7409",
            ),
            (
                "inspection mismatch",
                _execution(state="succeeded", reason_code="succeeded", response=response),
                _inspection(classification="running", reason_code="run_in_progress"),
                _expected_v1_payload(
                    state="outcome_unknown",
                    reason_code="outcome_unknown",
                ),
                "35ecb042a910d04a4e820f4cf131c799fb07de38fdd276cecebcae74ddfbbf38",
            ),
        )
        for label, execution, inspection, expected_payload, expected_digest in cases:
            with self.subTest(label=label):
                result = self._project(execution=execution, inspection=inspection)
                self.assertEqual(result.to_payload(), expected_payload)
                result_bytes = canonical_json_bytes(result.to_payload())
                self.assertEqual(
                    result_bytes,
                    canonical_json_bytes(expected_payload),
                )
                self.assertEqual(sha256(result_bytes).hexdigest(), expected_digest)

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

    def _read_evidence(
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
            evidence = subject._strictly_read_sequential_execution_evidence(
                app_home=Path("/tmp/brane"),
                invocation_id=INVOCATION_ID,
                memory_mode="disabled",
                execution=execution,
            )
        inspector.inspect.assert_called_once_with(job_id=JOB_ID, after_sequence=0, page_limit=1)
        return evidence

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


def _response(text: str) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.response.v1",
        "schema_version": 1,
        "job_id": JOB_ID,
        "run_id": RUN_ID,
        "move_count": 1,
        "final_move_id": FINAL_MOVE_ID,
        "output": [{"type": "text", "text": text}],
    }


def _expected_v1_payload(
    *,
    state: str,
    reason_code: str | None,
    lifecycle_present: bool = True,
    response: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.command_result.v1",
        "schema_version": 1,
        "state": state,
        "lifecycle_present": lifecycle_present,
        "challenge_id": CHALLENGE_ID if lifecycle_present else None,
        "invocation_id": INVOCATION_ID if lifecycle_present else None,
        "job_id": JOB_ID if lifecycle_present else None,
        "run_id": RUN_ID if lifecycle_present else None,
        "delegation_id": DELEGATION_ID if lifecycle_present else None,
        "reason_code": reason_code,
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": response,
        "observation_lane_state": "disabled" if lifecycle_present else None,
    }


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
