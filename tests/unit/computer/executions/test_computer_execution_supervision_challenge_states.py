from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.computer.executions.supervised_challenges import (
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    computer_execution_plan_commitment,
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

TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"


class ChallengeStateTests(unittest.TestCase):
    def test_same_second_prepare_approve_consume_is_valid(self) -> None:
        prepared = _prepared()
        self.assertEqual(prepared.state_changed_at, prepared.issued_at)
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        self.assertEqual(approved.approved_at, ISSUED_AT)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        self.assertEqual(consumed.consumed_at, ISSUED_AT)
        self.assertEqual(consumed.authority_id, AUTHORITY_ID)
        self.assertEqual(consumed.operation_id, OPERATION_ID)

    def test_expiry_from_each_active_state_and_retained_approval(self) -> None:
        prepared = _prepared()
        expired = expire_computer_supervised_challenge(prepared, transitioned_at=EXPIRES_AT)
        self.assertIs(expired.state, ComputerSupervisedChallengeState.EXPIRED)
        self.assertIs(
            expired.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        expired_approved = expire_computer_supervised_challenge(
            approved,
            transitioned_at=EXPIRES_AT,
        )
        self.assertEqual(expired_approved.approved_at, ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(expired_approved, approved_at=EXPIRES_AT)

    def test_invalidation_codes_are_legal_only_from_their_exact_active_state(self) -> None:
        prepared = _prepared()
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        prepared_codes = (
            ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        approved_codes = (
            ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
        )
        for state, allowed, denied in (
            (prepared, prepared_codes, approved_codes),
            (approved, approved_codes, prepared_codes),
        ):
            for code in allowed:
                with self.subTest(state=state.state, code=code):
                    invalidated = invalidate_computer_supervised_challenge(
                        state,
                        transitioned_at=ISSUED_AT,
                        invalidation_code=code,
                    )
                    self.assertIs(invalidated.state, ComputerSupervisedChallengeState.INVALIDATED)
                    self.assertIs(invalidated.invalidation_code, code)
            for code in denied:
                with (
                    self.subTest(state=state.state, denied_code=code),
                    self.assertRaises(ComputerExecutionSupervisionValidationError),
                ):
                    invalidate_computer_supervised_challenge(
                        state,
                        transitioned_at=ISSUED_AT,
                        invalidation_code=code,
                    )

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

    def test_reconstructed_invalidated_state_cannot_bypass_reason_matrix(self) -> None:
        prepared = _prepared()
        prepared_invalidated = invalidate_computer_supervised_challenge(
            prepared,
            transitioned_at=ISSUED_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared_invalidated,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
            )
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        approved_invalidated = invalidate_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                approved_invalidated,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )

    def test_timestamp_and_expiry_are_exact(self) -> None:
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), expires_at="2026-07-22T12:04:59Z")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), issued_at="2026-07-22T12:00:00+00:00")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_prepared(), state_changed_at="2026-07-22T11:59:59Z")

    def test_prepared_factory_derives_commitment_from_the_exact_token_and_plan(self) -> None:
        plan = _plan()
        first_token = ComputerExecutionChallengeToken(bytes(range(32)))
        second_token = ComputerExecutionChallengeToken(bytes(reversed(range(32))))
        first = _prepared(plan=plan, token=first_token)
        second = _prepared(plan=plan, token=second_token)
        self.assertEqual(
            first.plan_commitment,
            computer_execution_plan_commitment(plan, first_token),
        )
        self.assertEqual(
            second.plan_commitment,
            computer_execution_plan_commitment(plan, second_token),
        )
        self.assertNotEqual(first.plan_commitment, second.plan_commitment)


if __name__ == "__main__":
    unittest.main()
