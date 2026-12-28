from __future__ import annotations

import unittest

from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
)
from tests.support.computer.persistence.sqlite import (
    NOW,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
    _uuid,
)


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def test_prepare_expires_stale_active_state_before_quarantine_check(self) -> None:
        physical_resource = "expiry-before-quarantine"
        old_issued = "2026-07-22T11:50:00Z"
        source = self._prepare(
            _prepared_challenge(
                26,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-source",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        stale = self._prepare(
            _prepared_challenge(
                27,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-stale",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        approved_source = self._approve(
            source,
            now="2026-07-22T11:51:00Z",
        )
        self._record_intent(
            approved_source,
            authority_id=_uuid(26_001),
            operation_id=_uuid(26_002),
            recorded_at="2026-07-22T11:51:00Z",
        )
        candidate = _prepared_challenge(
            28,
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=NOW)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        expired = self.store.get_challenge(stale.challenge_id)
        assert expired is not None
        self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
        self.assertEqual(
            expired.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_expires_every_stale_active_state_before_insertion(self) -> None:
        old_issued = "2026-07-22T11:50:00Z"
        old_prepared = self._prepare(
            _prepared_challenge(20, issued_at=old_issued),
            now=old_issued,
        )
        old_approved_base = self._prepare(
            _prepared_challenge(21, issued_at=old_issued),
            now=old_issued,
        )
        old_approved = self._approve(
            old_approved_base,
            now="2026-07-22T11:51:00Z",
        )

        current = _prepared_challenge(22)
        self._prepare(current)

        expired_prepared = self.store.get_challenge(old_prepared.challenge_id)
        expired_approved = self.store.get_challenge(old_approved.challenge_id)
        assert expired_prepared is not None
        assert expired_approved is not None
        for expired in (expired_prepared, expired_approved):
            self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                expired.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode.EXPIRED,
            )
            self.assertEqual(expired.state_changed_at, NOW)
        self.assertIsNone(expired_prepared.approved_at)
        self.assertEqual(expired_approved.approved_at, old_approved.approved_at)


if __name__ == "__main__":
    unittest.main()
