from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.runtime import (
    JobState,
    MoveState,
    RunState,
    RuntimeValidationError,
    validate_job_transition,
    validate_move_transition,
    validate_run_transition,
)


class RuntimeDomainTests(unittest.TestCase):
    def test_job_state_transitions_are_explicit(self) -> None:
        validate_job_transition(JobState.QUEUED, JobState.RUNNING)
        validate_job_transition(JobState.QUEUED, JobState.CANCELLED)
        validate_job_transition(JobState.RUNNING, JobState.COMPLETED)
        validate_job_transition(JobState.RUNNING, JobState.FAILED)
        validate_job_transition(JobState.RUNNING, JobState.CANCELLED)

        with self.assertRaises(RuntimeValidationError):
            validate_job_transition(JobState.QUEUED, JobState.COMPLETED)
        with self.assertRaises(RuntimeValidationError):
            validate_job_transition(JobState.COMPLETED, JobState.RUNNING)

    def test_run_state_transitions_are_explicit(self) -> None:
        validate_run_transition(RunState.QUEUED, RunState.RUNNING)
        validate_run_transition(RunState.QUEUED, RunState.CANCELLED)
        validate_run_transition(RunState.RUNNING, RunState.COMPLETED)
        validate_run_transition(RunState.RUNNING, RunState.FAILED)
        validate_run_transition(RunState.RUNNING, RunState.CANCELLED)

        with self.assertRaises(RuntimeValidationError):
            validate_run_transition(RunState.QUEUED, RunState.COMPLETED)
        with self.assertRaises(RuntimeValidationError):
            validate_run_transition(RunState.FAILED, RunState.RUNNING)

    def test_move_state_transitions_are_explicit(self) -> None:
        validate_move_transition(MoveState.PENDING, MoveState.RUNNING)
        validate_move_transition(MoveState.PENDING, MoveState.SKIPPED)
        validate_move_transition(MoveState.RUNNING, MoveState.COMPLETED)
        validate_move_transition(MoveState.RUNNING, MoveState.FAILED)

        with self.assertRaises(RuntimeValidationError):
            validate_move_transition(MoveState.PENDING, MoveState.COMPLETED)
        with self.assertRaises(RuntimeValidationError):
            validate_move_transition(MoveState.COMPLETED, MoveState.RUNNING)


if __name__ == "__main__":
    unittest.main()
