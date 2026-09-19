from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.computer_executions.approvals import packets as challenge_packets
from branespace.app.services.computer_executions.custody.gates import (
    PhysicalResourceGateAcquireState,
)
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerExecutionDuplicateClassification,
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
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    ComputerExecutionDirectResultState,
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from tests.support.computer.service.fixtures import (
    AUTHORITY_ID,
    AUTHORITY_SCOPE,
    CHALLENGE_ID,
    EXPIRES_AT,
    IDEMPOTENCY_KEY,
    OPERATION_ID,
    QUARANTINING_OPERATION_ID,
    _fixture,
)
from tests.support.computer.service.harnesses import (
    _Harness,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_http_success_obeys_exact_effect_and_disclosure_order(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertEqual(result.provider_response, fixture.response)
        self.assertEqual(harness.handoff.invoke_count, 1)
        self.assertEqual(harness.persist_t2_calls, 1)
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "persistence.access_challenge",
                "physical.acquire",
                "physical.claim",
                "query.quarantine_snapshot",
                "catalog.prepare",
                "query.quarantine_snapshot",
                "catalog.freeze",
                "persistence.t1",
                "persistence.confirm_t1",
                "http.close",
                "handoff.claim",
                "clock.monotonic",
                "handoff.invoke",
                "persistence.t2",
                "persistence.confirm_t2",
                "physical.close_confirmed_t2",
            ],
        )
        self.assertEqual(harness.catalog.prepare_snapshots, [()])
        self.assertEqual(harness.catalog.freeze_snapshots, [()])
        self.assertIsNotNone(harness.last_persist_t1)
        assert harness.last_persist_t1 is not None
        http_idempotency = harness.last_persist_t1["http_idempotency"]
        self.assertEqual(http_idempotency.now, harness.last_persist_t1["recorded_at"])
        self.assertEqual(
            http_idempotency.scope.profile_namespace,
            COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        )
        self.assertIsNone(http_idempotency.scope.caller_plugin_id)
        self.assertIsNone(http_idempotency.scope.capability_name)
        self.assertIsNone(http_idempotency.scope.requested_provider_id)
        self.assertEqual(
            harness.handoff.last_invoke_kwargs["deadline_monotonic_ns"],
            120_000_001_000,
        )
        self.assertEqual(harness.handoff.last_invoke_kwargs["request"], fixture.request)
        self.assertEqual(harness.handoff.last_invoke_kwargs["limits"], fixture.limits)

    def test_cli_uses_same_service_without_any_idempotency_interaction(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        self.assertNotIn("persistence.classify", harness.events)
        self.assertNotIn("http.acquire", harness.events)
        self.assertNotIn("http.close", harness.events)
        assert harness.last_persist_t1 is not None
        self.assertIsNone(harness.last_persist_t1["http_idempotency"])
        self.assertIsNone(harness.gates.last_physical_kwargs["http_idempotency_lease"])

    def test_posix_and_windows_packets_each_parse_under_exactly_one_contract(self) -> None:
        for contract_id in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        ):
            with self.subTest(contract_id=contract_id):
                fixture = _fixture(request_contract_id=contract_id)
                harness = _Harness(fixture)
                result = harness.execute()
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.SUCCEEDED,
                )
                self.assertEqual(
                    harness.handoff.last_invoke_kwargs["request"].contract_id,
                    contract_id,
                )

    def test_zero_or_dual_contract_parse_is_denied_before_durable_access(self) -> None:
        fixture = _fixture()
        invalid_command = ExecuteSupervisedComputerCommand(
            packet_payload={"invalid": True},
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=IDEMPOTENCY_KEY,
        )
        invalid_harness = _Harness(fixture)
        result = invalid_harness.execute(invalid_command)
        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertEqual(invalid_harness.events, [])

        dual_harness = _Harness(fixture)
        original_parser = challenge_packets.parse_computer_execution_challenge_packet

        def dual_parser(value: object, *, contract_id: str) -> object:
            del contract_id
            return original_parser(
                value,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

        with (
            dual_harness.installed(),
            patch.object(
                challenge_packets,
                "parse_computer_execution_challenge_packet",
                dual_parser,
            ),
        ):
            result = dual_harness.service().execute_supervised(fixture.command)
        self.assertIs(result.state, ComputerExecutionDirectResultState.COMMAND_DENIED)
        self.assertEqual(dual_harness.events, [])

    def test_packet_mac_reference_origin_scope_and_token_key_mismatches_are_denied(
        self,
    ) -> None:
        fixture = _fixture()
        cases: list[ExecuteSupervisedComputerCommand] = []
        bad_mac = dict(fixture.packet_payload)
        bad_mac["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=bad_mac,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.http",
                authority_scope="bearer:wrong-scope",
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.cli",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=None,
            )
        )
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=fixture.packet_payload,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=fixture.token.to_transport_value(),
            )
        )
        changed_reference = dict(fixture.packet_payload)
        changed_reference["resource_reference"] = "00000000-0000-4000-8000-000000000199"
        cases.append(
            ExecuteSupervisedComputerCommand(
                packet_payload=changed_reference,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=IDEMPOTENCY_KEY,
            )
        )

        for index, command in enumerate(cases):
            with self.subTest(index=index):
                harness = _Harness(fixture)
                result = harness.execute(command)
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.COMMAND_DENIED,
                )
                self.assertEqual(harness.events, ["persistence.read_challenge"])
                self.assertEqual(harness.handoff.invoke_count, 0)

    def test_non_ascii_http_idempotency_key_is_not_mistaken_for_the_token(self) -> None:
        fixture = _fixture()
        command = ExecuteSupervisedComputerCommand(
            packet_payload=fixture.packet_payload,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="żądanie-1",
        )
        harness = _Harness(fixture)

        result = harness.execute(command)

        self.assertIs(result.state, ComputerExecutionDirectResultState.SUCCEEDED)
        assert harness.last_persist_t1 is not None
        self.assertEqual(
            harness.last_persist_t1["http_idempotency"].idempotency_key,
            "żądanie-1",
        )

    def test_missing_challenge_is_challenge_required(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.read_challenge = None

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.CHALLENGE_REQUIRED)
        self.assertEqual(result.challenge_id, CHALLENGE_ID)
        self.assertEqual(harness.events, ["persistence.read_challenge"])

    def test_packet_is_reverified_after_mutable_challenge_access(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.accessed_challenge = replace(
            fixture.approved_challenge,
            binding_digest="sha256:" + ("9" * 64),
        )

        result = harness.execute()

        self.assertIs(
            result.state,
            ComputerExecutionDirectResultState.COMMAND_DENIED,
        )
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "persistence.access_challenge",
                "http.close",
            ],
        )
        self.assertNotIn("physical.acquire", harness.events)
        self.assertEqual(harness.handoff.invoke_count, 0)

    def test_http_duplicate_and_conflict_return_before_catalog_or_gate(self) -> None:
        fixture = _fixture()
        for classification, expected in (
            (
                ComputerExecutionDuplicateClassification.IN_PROGRESS,
                ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            ),
            (
                ComputerExecutionDuplicateClassification.COMPLETED,
                ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            ),
            (
                ComputerExecutionDuplicateClassification.CONFLICT,
                ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            ),
        ):
            with self.subTest(classification=classification):
                harness = _Harness(fixture)
                harness.duplicate_classifications = [harness._duplicate(classification)]
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertEqual(
                    harness.events,
                    ["persistence.read_challenge", "persistence.classify"],
                )
                self.assertNotIn("catalog.prepare", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)

    def test_consumed_challenge_can_return_matching_duplicate_without_mounting(self) -> None:
        fixture = _fixture()
        consumed = consume_computer_supervised_challenge(
            fixture.approved_challenge,
            transitioned_at="2026-07-22T12:00:02Z",
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        harness = _Harness(fixture)
        harness.read_challenge = consumed
        harness.duplicate_classifications = [
            harness._duplicate(ComputerExecutionDuplicateClassification.COMPLETED)
        ]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.DUPLICATE_COMPLETED)
        self.assertNotIn("catalog.prepare", harness.events)

    def test_http_reclassifies_under_gate_before_catalog(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.duplicate_classifications = [
            harness._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
            harness._duplicate(ComputerExecutionDuplicateClassification.COMPLETED),
        ]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.DUPLICATE_COMPLETED)
        self.assertEqual(
            harness.events,
            [
                "persistence.read_challenge",
                "persistence.classify",
                "http.acquire",
                "persistence.classify",
                "http.close",
            ],
        )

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
