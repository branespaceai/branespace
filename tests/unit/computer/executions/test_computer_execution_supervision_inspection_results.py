from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
    ComputerExecutionOperationInspection,
    computer_resource_quarantine_for_operation,
    parse_computer_execution_direct_result,
    parse_computer_execution_operation_inspection,
    revalidate_computer_execution_direct_result,
    revalidate_computer_execution_operation_inspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    computer_execution_http_idempotency_request_digest,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    ComputerExecutionDirectResultState,
    ComputerExecutionDuplicateState,
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    parse_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
    COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
)
from tests.support.computer.direct_supervision import (
    CHALLENGE_ID,
    DIGEST_2,
    DIGEST_6,
    INTENT_EVENT_ID,
    ISSUED_AT,
    OPERATION_ID,
    _consumed,
    _plan,
    _resource_values,
)

TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"


class InspectionTests(unittest.TestCase):
    def _inspection_parts(self):
        limits, policy, binding = _resource_values()
        plan = _plan(
            binding_digest=binding.digest,
            policy_digest=policy.digest,
            limits_digest=limits.digest,
        )
        challenge, authority = _consumed(
            plan=plan,
            physical_resource_lock_id=binding.physical_resource_lock_id,
        )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        return limits, policy, binding, authority, operation

    def test_intent_inspection_requires_exact_quarantine_links(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        quarantine = computer_resource_quarantine_for_operation(operation)
        inspection = ComputerExecutionOperationInspection(
            schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
            operation=operation,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            quarantine=quarantine,
            terminal_present=False,
        )
        self.assertEqual(
            parse_computer_execution_operation_inspection(inspection.to_payload()),
            inspection,
        )
        self.assertIs(revalidate_computer_execution_operation_inspection(inspection), inspection)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_operation_inspection(
                {**inspection.to_payload(), "unknown": True}
            )
        self.assertEqual(inspection.binding.schema_id, COMPUTER_EXECUTION_BINDING_SCHEMA_ID)
        self.assertEqual(inspection.policy.schema_id, COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(inspection, quarantine=replace(quarantine, operation_id=OTHER_ID))
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(inspection, terminal_present=True, quarantine=None)
        predating_operation = replace(
            operation,
            created_at="2026-07-22T11:59:59Z",
            updated_at="2026-07-22T11:59:59Z",
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                inspection,
                operation=predating_operation,
                quarantine=computer_resource_quarantine_for_operation(predating_operation),
            )

    def test_terminal_inspection_rejects_quarantine(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        terminal = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=TERMINAL_EVENT_ID,
            provider_outcome="completed",
            recorded_at=ISSUED_AT,
        )
        ComputerExecutionOperationInspection(
            schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
            operation=terminal,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            quarantine=None,
            terminal_present=True,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=terminal,
                authority=authority,
                binding=binding,
                policy=policy,
                limits=limits,
                quarantine=computer_resource_quarantine_for_operation(operation),
                terminal_present=True,
            )

    def test_operation_authority_digest_mismatch_is_rejected(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        mismatched = replace(operation, authority_digest=DIGEST_2)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=mismatched,
                authority=authority,
                binding=binding,
                policy=policy,
                limits=limits,
                quarantine=computer_resource_quarantine_for_operation(mismatched),
                terminal_present=False,
            )

    def test_inspection_rejects_limits_for_another_platform_even_when_digests_link(self) -> None:
        _, _, binding = _resource_values()
        windows_limits = ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120_000,
            stdout_bytes=786_432,
            stderr_bytes=786_432,
            argument_count=128,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
            concurrency=1,
        )
        windows_policy = seal_computer_execution_direct_policy(limits=windows_limits)
        binding_payload = dict(binding.payload)
        binding_payload["policy_digest"] = windows_policy.digest
        binding_payload["limits_digest"] = windows_limits.digest
        digest_input = dict(binding_payload)
        digest_input.pop("binding_digest")
        envelope = {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
            "binding": digest_input,
        }
        binding_payload["binding_digest"] = (
            "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
        )
        mismatched_binding = parse_computer_execution_binding(binding_payload)
        plan = _plan(
            binding_digest=mismatched_binding.digest,
            policy_digest=windows_policy.digest,
            limits_digest=windows_limits.digest,
        )
        challenge, authority = _consumed(
            plan=plan,
            physical_resource_lock_id=mismatched_binding.physical_resource_lock_id,
        )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=operation,
                authority=authority,
                binding=mismatched_binding,
                policy=windows_policy,
                limits=windows_limits,
                quarantine=computer_resource_quarantine_for_operation(operation),
                terminal_present=False,
            )


class DigestAndResultTests(unittest.TestCase):
    def test_http_digest_has_the_exact_content_free_envelope(self) -> None:
        commitment = "hmac-sha256:" + ("c" * 64)
        authority_scope = "bearer:principal"
        expected_envelope = {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
            "request": {
                "binding_digest": DIGEST_6,
                "challenge_id": CHALLENGE_ID,
                "plan_commitment": commitment,
                "request_schema_id": COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
            },
            "scope": {
                "authority_scope": authority_scope,
                "command_name": COMPUTER_EXECUTION_COMMAND_NAME,
                "command_origin": "local.http",
                "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
            },
        }
        expected = "sha256:" + hashlib.sha256(canonical_json_bytes(expected_envelope)).hexdigest()
        self.assertEqual(
            computer_execution_http_idempotency_request_digest(
                binding_digest=DIGEST_6,
                challenge_id=CHALLENGE_ID,
                plan_commitment=commitment,
                request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
                authority_scope=authority_scope,
            ),
            expected,
        )
        self.assertNotIn("selected_provider_id", canonical_json_bytes(expected_envelope).decode())

    def test_every_result_state_validates_its_exact_matrix(self) -> None:
        response = ComputerExecutionResponse.from_payload(
            {"schema_version": 1, "outcome": "launch_failed"},
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        for state in ComputerExecutionDirectResultState:
            duplicate_state = None
            operation_id = None
            resource_quarantined = False
            provider_response = None
            if state is ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS:
                duplicate_state = ComputerExecutionDuplicateState.IN_PROGRESS
                operation_id = OPERATION_ID
                resource_quarantined = True
            elif state is ComputerExecutionDirectResultState.DUPLICATE_COMPLETED:
                duplicate_state = ComputerExecutionDuplicateState.COMPLETED
                operation_id = OPERATION_ID
            elif state in {
                ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
                ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
            }:
                operation_id = OPERATION_ID
                resource_quarantined = True
            elif state is ComputerExecutionDirectResultState.SUCCEEDED:
                operation_id = OPERATION_ID
                provider_response = response
            with self.subTest(state=state):
                result = ComputerExecutionDirectResult(
                    schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
                    state=state,
                    challenge_id=CHALLENGE_ID,
                    operation_id=operation_id,
                    reason_code="bounded_reason",
                    resource_quarantined=resource_quarantined,
                    duplicate_state=duplicate_state,
                    provider_response=provider_response,
                )
                self.assertIs(result.state, state)
                parsed = parse_computer_execution_direct_result(
                    result.to_payload(),
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                )
                self.assertEqual(parsed, result)
                self.assertIs(revalidate_computer_execution_direct_result(result), result)
                with self.assertRaises(ComputerExecutionSupervisionValidationError):
                    parse_computer_execution_direct_result(
                        {**result.to_payload(), "unknown": True},
                        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                    )

    def test_result_rejects_bad_reason_nullability_and_response_replay(self) -> None:
        base = ComputerExecutionDirectResult(
            schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
            state=ComputerExecutionDirectResultState.UNAVAILABLE,
            challenge_id=None,
            operation_id=None,
            reason_code=None,
            resource_quarantined=False,
            duplicate_state=None,
            provider_response=None,
        )
        for reason in ("", "Uppercase", "has-dash", "a" * 65):
            with (
                self.subTest(reason=reason),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                replace(base, reason_code=reason)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                base,
                state=ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                resource_quarantined=True,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                base,
                state=ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
                operation_id=OPERATION_ID,
            )
        response = ComputerExecutionResponse.from_payload(
            {"schema_version": 1, "outcome": "launch_failed"},
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(base, provider_response=response)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_direct_result(
                base.to_payload(),
                contract_id="computer.execute.unsupported.v1",
            )


if __name__ == "__main__":
    unittest.main()
