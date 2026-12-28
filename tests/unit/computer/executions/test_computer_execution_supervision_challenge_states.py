from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.computer.executions.supervised_challenges import (
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from tests.support.computer.supervision.direct import (
    AUTHORITY_ID,
    EXPIRES_AT,
    ISSUED_AT,
    OPERATION_ID,
    _plan,
    _prepared,
)


class ChallengeStateTests(unittest.TestCase):
    def test_illegal_or_late_transitions_fail_closed(self) -> None:
        prepared = _prepared()
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            approve_computer_supervised_challenge(approved, transitioned_at=ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            expire_computer_supervised_challenge(consumed, transitioned_at=EXPIRES_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            approve_computer_supervised_challenge(prepared, transitioned_at=EXPIRES_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            invalidate_computer_supervised_challenge(
                prepared,
                transitioned_at=EXPIRES_AT,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            expire_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)

    def test_state_dependent_nullability_is_enforced(self) -> None:
        prepared = _prepared()
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(prepared, approved_at=ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared,
                state=ComputerSupervisedChallengeState.CONSUMED,
                state_changed_at=ISSUED_AT,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared,
                state=ComputerSupervisedChallengeState.EXPIRED,
                state_changed_at=EXPIRES_AT,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
            )

    def test_timestamp_and_expiry_are_exact(self) -> None:
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), expires_at="2026-07-22T12:04:59Z")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), issued_at="2026-07-22T12:00:00+00:00")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_prepared(), state_changed_at="2026-07-22T11:59:59Z")


if __name__ == "__main__":
    unittest.main()
