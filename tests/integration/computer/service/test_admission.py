from __future__ import annotations

import unittest

from branespace.app.services.computer_executions.custody.gates import (
    PhysicalResourceGateAcquireState,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    consume_computer_supervised_challenge,
    expire_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionDirectResultState,
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from tests.support.computer.service.fixtures import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    EXPIRES_AT,
    OPERATION_ID,
    QUARANTINING_OPERATION_ID,
    _fixture,
)
from tests.support.computer.service.harnesses import (
    _Harness,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_missing_challenge_is_challenge_required(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.read_challenge = None

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.CHALLENGE_REQUIRED)
        self.assertEqual(result.challenge_id, CHALLENGE_ID)
        self.assertEqual(harness.events, ["persistence.read_challenge"])

    def test_access_time_states_fail_without_provider_work(self) -> None:
        fixture = _fixture()
        expired = expire_computer_supervised_challenge(
            fixture.prepared_challenge,
            transitioned_at=EXPIRES_AT,
        )
        consumed = consume_computer_supervised_challenge(
            fixture.approved_challenge,
            transitioned_at="2026-07-22T12:00:02Z",
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        for challenge, expected in (
            (
                expired,
                ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
            ),
            (
                fixture.prepared_challenge,
                ComputerExecutionDirectResultState.APPROVAL_DENIED,
            ),
            (
                consumed,
                ComputerExecutionDirectResultState.APPROVAL_DENIED,
            ),
        ):
            with self.subTest(state=challenge.state):
                harness = _Harness(fixture)
                harness.accessed_challenge = challenge
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertNotIn("catalog.prepare", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)
                self.assertIn("http.close", harness.events)

    def test_physical_busy_and_process_quarantine_are_distinct(self) -> None:
        fixture = _fixture()
        busy = _Harness(fixture)
        busy.gates.physical_state = PhysicalResourceGateAcquireState.BUSY
        busy_result = busy.execute()
        self.assertIs(busy_result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(busy_result.reason_code, "resource_busy")
        self.assertNotIn("catalog.prepare", busy.events)

        quarantined = _Harness(fixture)
        quarantined.gates.physical_state = PhysicalResourceGateAcquireState.QUARANTINED
        quarantine_result = quarantined.execute()
        self.assertIs(
            quarantine_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(quarantine_result.operation_id, QUARANTINING_OPERATION_ID)
        self.assertNotIn("catalog.prepare", quarantined.events)

    def test_full_durable_quarantine_snapshots_guard_prepare_and_freeze(self) -> None:
        fixture = _fixture()
        lock_id = fixture.binding.physical_resource_lock_id

        first = _Harness(fixture)
        first.quarantine_snapshots = [(lock_id,)]
        first_result = first.execute()
        self.assertIs(
            first_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertNotIn("catalog.prepare", first.events)
        self.assertIn("query.quarantine_operation", first.events)

        second = _Harness(fixture)
        second.quarantine_snapshots = [(), (lock_id,)]
        second_result = second.execute()
        self.assertIs(
            second_result.state,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        )
        self.assertIn("catalog.prepare", second.events)
        self.assertNotIn("catalog.freeze", second.events)

        unknown = _Harness(fixture)
        unknown.quarantine_snapshots = [(lock_id,)]
        unknown.quarantining_operation = None
        unknown_result = unknown.execute()
        self.assertIs(
            unknown_result.state,
            ComputerExecutionDirectResultState.UNAVAILABLE,
        )
        self.assertIsNone(unknown_result.operation_id)

    def test_each_catalog_drift_code_is_durably_invalidated_before_denial(self) -> None:
        fixture = _fixture()
        expected = {
            MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED: (
                ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED
            ),
            MountedComputerResourceIdentityDriftCode.BINDING_CHANGED: (
                ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED
            ),
            MountedComputerResourceIdentityDriftCode.POLICY_CHANGED: (
                ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED
            ),
            MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED: (
                ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED
            ),
        }
        for drift_code, invalidation_code in expected.items():
            for phase in ("prepare", "freeze"):
                with self.subTest(code=drift_code, phase=phase):
                    harness = _Harness(fixture)
                    error = MountedComputerResourceIdentityDrift(drift_code)
                    if phase == "prepare":
                        harness.catalog.prepare_error = error
                    else:
                        harness.catalog.freeze_error = error
                    result = harness.execute()
                    self.assertIs(
                        result.state,
                        ComputerExecutionDirectResultState.APPROVAL_DENIED,
                    )
                    self.assertEqual(result.reason_code, invalidation_code.value)
                    self.assertEqual(harness.invalidate_codes, [invalidation_code])
                    self.assertEqual(harness.handoff.invoke_count, 0)

    def test_operational_catalog_unavailability_does_not_invalidate_challenge(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.catalog.prepare_error = MountedComputerResourcesUnavailable("fixed unavailable")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(harness.invalidate_codes, [])
        self.assertEqual(harness.handoff.invoke_count, 0)

    def test_packet_contract_must_match_fresh_prepared_binding(self) -> None:
        fixture = _fixture(
            request_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            binding_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
        )
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertIn("catalog.prepare", harness.events)
        self.assertNotIn("catalog.freeze", harness.events)
        self.assertEqual(harness.handoff.invoke_count, 0)


if __name__ == "__main__":
    unittest.main()
