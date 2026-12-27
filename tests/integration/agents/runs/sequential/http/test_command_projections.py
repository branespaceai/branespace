from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpDurableMetadataValidationError,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agents.runs.sequential.http.commands.projections import (
    project_sequential_http_cancellation_control_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
    AgentRunSequentialObservationLaneState,
)
from tests.integration.agents.runs.sequential.http import test_commands as command_tests

_metadata = command_tests._metadata


class SequentialHttpCommandProjectionTests(unittest.TestCase):
    setUp = command_tests.SequentialHttpCommandCoordinatorTests._set_up_commands

    def test_metadata_evidence_lanes_distinguish_running_from_terminal_reads(self) -> None:
        with self.assertRaises(SequentialHttpDurableMetadataValidationError):
            replace(
                _metadata(
                    self.start_input,
                    SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                    SequentialHttpDurableMetadataState.RUNNING,
                ),
                observation_lane_state=AgentRunSequentialObservationLaneState.SUCCEEDED,
            )
        terminal = replace(
            _metadata(
                self.start_input,
                SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                SequentialHttpDurableMetadataState.COMPLETED,
            ),
            observation_lane_state=AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )
        self.assertIs(
            terminal.observation_lane_state,
            AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )

    def test_lifecycle_absent_cancellation_evidence_requires_null_invocation(self) -> None:
        absent = _metadata(
            self.cancellation_input,
            SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
        )

        with self.assertRaises(SequentialHttpDurableMetadataValidationError):
            replace(absent, invocation_id="")

    def test_live_cancellation_projection_requires_exact_durable_state_and_lane(self) -> None:
        purpose = SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION
        cases = (
            (
                SequentialHttpDurableMetadataState.CANCELLED,
                "cancelled",
                "operator_cancelled",
                AgentRunSequentialCommandResultState.CANCELLED,
            ),
            (
                SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
                "cancellation_in_progress",
                "cancellation_in_progress",
                AgentRunSequentialCommandResultState.CANCELLATION_IN_PROGRESS,
            ),
            (
                SequentialHttpDurableMetadataState.REVISION_CONFLICT,
                "revision_conflict",
                "delegation_revision_changed",
                AgentRunSequentialCommandResultState.REVISION_CONFLICT,
            ),
            (
                SequentialHttpDurableMetadataState.COMPLETED,
                "already_terminal",
                "already_terminal",
                AgentRunSequentialCommandResultState.ALREADY_TERMINAL,
            ),
            (
                SequentialHttpDurableMetadataState.READ_UNAVAILABLE,
                "unavailable",
                "structural_invalid",
                AgentRunSequentialCommandResultState.UNAVAILABLE,
            ),
            (
                SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN,
                "outcome_unknown",
                "internal detail",
                AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
            ),
        )
        for metadata_state, raw_state, reason, expected in cases:
            with self.subTest(state=raw_state):
                result = project_sequential_http_cancellation_control_result(
                    command_input=self.cancellation_input,
                    evidence=_metadata(self.cancellation_input, purpose, metadata_state),
                    state=raw_state,
                    reason_code=reason,
                )
                self.assertIs(result.state, expected)
                self.assertIsNone(result.response)

        incomplete_terminal = replace(
            _metadata(
                self.cancellation_input,
                purpose,
                SequentialHttpDurableMetadataState.CANCELLED,
            ),
            observation_lane_state=AgentRunSequentialObservationLaneState.IN_PROGRESS,
        )
        for evidence, raw_state in (
            (
                _metadata(
                    self.cancellation_input,
                    purpose,
                    SequentialHttpDurableMetadataState.RUNNING,
                ),
                "cancelled",
            ),
            (
                _metadata(
                    self.cancellation_input,
                    SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED,
                    SequentialHttpDurableMetadataState.CANCELLED,
                ),
                "cancelled",
            ),
            (incomplete_terminal, "cancelled"),
            (incomplete_terminal, "revoked"),
        ):
            with self.subTest(mismatch=raw_state, lane=evidence.observation_lane_state):
                result = project_sequential_http_cancellation_control_result(
                    command_input=self.cancellation_input,
                    evidence=evidence,
                    state=raw_state,
                    reason_code="operator_cancelled",
                )
                self.assertIs(
                    result.state,
                    AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(result.response)


if __name__ == "__main__":
    unittest.main()
