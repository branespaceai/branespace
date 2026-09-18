from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    SequentialRunDelegationValidationError,
    clear_sequential_run_delegation_active_operation,
    expire_sequential_run_delegation_at_access,
    new_active_sequential_run_delegation,
    quarantine_sequential_run_delegation_outcome_unknown,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerLimits,
    SequentialRunComputerOperationInspection,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    build_sequential_run_computer_execution_intent,
    build_sequential_run_computer_execution_terminal,
    create_intent_sequential_run_computer_operation,
    seal_sequential_run_computer_policy,
    sequential_run_computer_operation_inspection_record,
    sequential_run_computer_operation_request_commitment,
    sequential_run_computer_operation_request_commitment_matches,
    sequential_run_computer_policy_digest,
    terminalize_sequential_run_computer_operation,
    validate_sequential_run_computer_execution_terminal_intent,
    validate_sequential_run_computer_operation_record_payload,
    validate_sequential_run_computer_terminal_operation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_AGENT_BINDING_DIGEST = "sha256:" + ("1" * 64)
_PHYSICAL_LOCK_ID = "sha256:" + ("2" * 64)
_PRINCIPAL_DIGEST = "sha256:" + ("3" * 64)
_MANIFEST_DIGEST = "sha256:" + ("4" * 64)
_ARTIFACT_REVISION = "sha256:" + ("5" * 64)
_DESCRIPTOR_DIGEST = "sha256:" + ("6" * 64)
_CONSUMED_AT = "2026-07-26T12:00:02Z"
_EXPIRES_AT = "2026-07-26T12:10:02Z"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _limits() -> SequentialRunComputerLimits:
    return SequentialRunComputerLimits(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID,
            "schema_version": 1,
            "deadline_milliseconds": 30_000,
            "stdout_bytes": 1024,
            "stderr_bytes": 1024,
            "argument_count": 8,
            "argument_bytes": 128,
            "aggregate_argument_bytes": 1024,
            "command_line_limit": None,
            "command_line_unit": "none",
            "concurrency": 1,
        }
    )


def _policy(*, allowance: int = 2):
    return seal_sequential_run_computer_policy(
        presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        limits=_limits(),
        predicate_count=1,
        computer_allowance=allowance,
        delegation_lifetime_seconds=600,
    )


def _binding(*, allowance: int = 2) -> dict[str, object]:
    limits = _limits()
    policy = _policy(allowance=allowance)
    return {
        "schema_id": "computer.execute.binding.trusted_host.run_delegated.v1",
        "schema_version": 1,
        "profile_id": "computer.execute.run_delegated.agent_sequential.v1",
        "capability_name": "computer.execute",
        "host_generation_id": _id(3),
        "provider_id": "computer.example",
        "provider_plugin_id": "plugin.computer.example",
        "activated_manifest_digest": _MANIFEST_DIGEST,
        "runtime_artifact_revision": _ARTIFACT_REVISION,
        "contract_steward_plugin_id": "ai.branespace.core.computer_resources",
        "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        "runtime_sidecar_steward_plugin_id": "ai.branespace.core.computer_resources",
        "runtime_sidecar_contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        "runtime_sidecar_contract_digest": (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
        ),
        "resource_reference": _id(4),
        "provider_resource_id": "local-machine",
        "resource_descriptor_revision": "descriptor-v1",
        "resource_descriptor_digest": _DESCRIPTOR_DIGEST,
        "physical_resource_lock_id": _PHYSICAL_LOCK_ID,
        "platform_family": "posix",
        "principal_class": "current_user",
        "principal_digest": _PRINCIPAL_DIGEST,
        "trust_class": "trusted_host",
        "containment": "none",
        "policy_digest": policy.digest,
        "limits_digest": limits.digest,
    }


def _scope(*, allowance: int = 2) -> SequentialRunDelegationScope:
    binding = _binding(allowance=allowance)
    limits = _limits()
    policy = _policy(allowance=allowance)
    return SequentialRunDelegationScope(
        {
            "schema_id": "computer.execute.run_delegation_scope.v1",
            "schema_version": 1,
            "delegation_id": _id(11),
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "command_origin": "local.cli",
            "authority_scope": "app_home:/tmp/brane",
            "challenge_id": _id(12),
            "invocation_id": _id(15),
            "job_id": _id(20),
            "run_id": _id(21),
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "agent_binding_digest": _AGENT_BINDING_DIGEST,
            "computer_binding_digest": sequential_computer_binding_digest(binding),
            "physical_resource_lock_id": _PHYSICAL_LOCK_ID,
            "principal_digest": _PRINCIPAL_DIGEST,
            "policy_digest": policy.digest,
            "limits_digest": limits.digest,
            "predicate_count": 1,
            "plan_commitment": _PLAN_COMMITMENT,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "allowance_total": allowance,
            "concurrency": 1,
            "issued_at": "2026-07-26T12:00:00Z",
            "approved_at": "2026-07-26T12:00:01Z",
            "consumed_at": _CONSUMED_AT,
            "expires_at": _EXPIRES_AT,
        }
    )


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _reserved_delegation(*, allowance: int = 2):
    active = new_active_sequential_run_delegation(_scope(allowance=allowance))
    return reserve_sequential_run_delegation_operation(
        active,
        expected_revision=1,
        operation_id=_id(10),
        transitioned_at="2026-07-26T12:00:03Z",
    )


def _intent(*, allowance: int = 2) -> SequentialRunComputerExecutionIntent:
    delegation = _reserved_delegation(allowance=allowance)
    binding = _binding(allowance=allowance)
    return build_sequential_run_computer_execution_intent(
        delegation=delegation,
        operation_id=_id(10),
        invocation_id=_id(15),
        job_id=_id(20),
        run_id=_id(21),
        move_id=_id(22),
        move_sequence=1,
        agent_binding_digest=_AGENT_BINDING_DIGEST,
        binding=binding,
        policy=_policy(allowance=allowance),
        limits=_limits(),
        operation_request_commitment=sequential_run_computer_operation_request_commitment(
            challenge_token=_TOKEN,
            operation_id=_id(10),
            delegation_id=_id(11),
            allowance_ordinal=1,
            request=_request(),
        ),
        recorded_at="2026-07-26T12:00:03Z",
    )


class SequentialRunComputerExecutionTests(unittest.TestCase):
    def test_operation_request_commitment_matches_fixed_vector(self) -> None:
        expected = "hmac-sha256:df190e330bdad63d8db1585bc4eb8927de01793d848e9c06e92f399d608dea2c"
        self.assertEqual(
            sequential_run_computer_operation_request_commitment(
                challenge_token=_TOKEN,
                operation_id=_id(10),
                delegation_id=_id(11),
                allowance_ordinal=1,
                request=_request(),
            ),
            expected,
        )
        self.assertTrue(
            sequential_run_computer_operation_request_commitment_matches(
                challenge_token=_TOKEN,
                operation_id=_id(10),
                delegation_id=_id(11),
                allowance_ordinal=1,
                request=_request(),
                operation_request_commitment=expected,
            )
        )
        self.assertFalse(
            sequential_run_computer_operation_request_commitment_matches(
                challenge_token=_TOKEN,
                operation_id=_id(10),
                delegation_id=_id(11),
                allowance_ordinal=1,
                request=_request(),
                operation_request_commitment="hmac-sha256:" + ("0" * 64),
            )
        )
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            sequential_run_computer_operation_request_commitment(
                challenge_token=_TOKEN + "=",
                operation_id=_id(10),
                delegation_id=_id(11),
                allowance_ordinal=1,
                request=_request(),
            )

    def test_limits_and_policy_are_closed_and_digest_sensitive(self) -> None:
        limits = _limits()
        policy = _policy()
        self.assertEqual(policy.payload["limits_digest"], limits.digest)
        altered = dict(policy.payload)
        altered["computer_allowance"] = 3
        self.assertNotEqual(sequential_run_computer_policy_digest(altered), policy.digest)

        invalid = dict(limits.payload)
        invalid["extra"] = True
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            SequentialRunComputerLimits(invalid)
        invalid_policy = dict(policy.payload)
        invalid_policy["allowed_origins"] = ["local.http", "local.cli"]
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            sequential_run_computer_policy_digest(invalid_policy)

    def test_delegation_reservation_and_known_terminal_preserve_finite_state(self) -> None:
        active = new_active_sequential_run_delegation(_scope(allowance=2))
        reserved = reserve_sequential_run_delegation_operation(
            active,
            expected_revision=1,
            operation_id=_id(10),
            transitioned_at="2026-07-26T12:00:03Z",
        )
        self.assertEqual(reserved.state, SequentialRunDelegationState.ACTIVE)
        self.assertEqual(reserved.allowance_reserved, 1)
        self.assertEqual(reserved.next_allowance_ordinal, 2)
        self.assertEqual(reserved.revision, 2)

        cleared = clear_sequential_run_delegation_active_operation(
            reserved,
            expected_revision=2,
            operation_id=_id(10),
            transitioned_at="2026-07-26T12:00:04Z",
        )
        exhausted = reserve_sequential_run_delegation_operation(
            cleared,
            expected_revision=3,
            operation_id=_id(13),
            transitioned_at="2026-07-26T12:00:05Z",
        )
        self.assertEqual(exhausted.state, SequentialRunDelegationState.EXHAUSTED)
        self.assertEqual(exhausted.allowance_reserved, 2)
        revoked = revoke_sequential_run_delegation(
            exhausted,
            transitioned_at="2026-07-26T12:00:06Z",
        )
        known_terminal = clear_sequential_run_delegation_active_operation(
            revoked,
            expected_revision=5,
            operation_id=_id(13),
            transitioned_at="2026-07-26T12:00:07Z",
        )
        self.assertEqual(known_terminal.state, SequentialRunDelegationState.REVOKED)
        self.assertIsNone(known_terminal.active_operation_id)
        self.assertEqual(known_terminal.allowance_reserved, 2)
        self.assertEqual(known_terminal.revision, 6)

    def test_expiry_is_ordered_admission_only_and_equality_is_expired(self) -> None:
        active = new_active_sequential_run_delegation(_scope())
        with self.assertRaises(SequentialRunDelegationValidationError):
            expire_sequential_run_delegation_at_access(
                active,
                expected_revision=1,
                observed_at="2026-07-26T12:00:01Z",
            )
        with self.assertRaises(SequentialRunDelegationValidationError):
            expire_sequential_run_delegation_at_access(
                active,
                expected_revision=1,
                observed_at="2026-07-26T12:10:01Z",
            )
        expired = expire_sequential_run_delegation_at_access(
            active,
            expected_revision=1,
            observed_at=_EXPIRES_AT,
        )
        self.assertEqual(expired.state, SequentialRunDelegationState.EXPIRED)
        self.assertEqual(expired.revision, 2)
        with self.assertRaises(SequentialRunDelegationValidationError):
            reserve_sequential_run_delegation_operation(
                active,
                expected_revision=1,
                operation_id=_id(10),
                transitioned_at=_EXPIRES_AT,
            )

        reserved = _reserved_delegation()
        expired_in_flight = expire_sequential_run_delegation_at_access(
            reserved,
            expected_revision=2,
            observed_at=_EXPIRES_AT,
        )
        self.assertEqual(expired_in_flight.state, SequentialRunDelegationState.EXPIRED)
        self.assertEqual(expired_in_flight.active_operation_id, _id(10))
        cleared = clear_sequential_run_delegation_active_operation(
            expired_in_flight,
            expected_revision=3,
            operation_id=_id(10),
            transitioned_at="2026-07-26T12:10:03Z",
        )
        self.assertEqual(cleared.state, SequentialRunDelegationState.EXPIRED)

    def test_outcome_unknown_quarantine_preserves_operation_and_is_terminal(self) -> None:
        reserved = _reserved_delegation()
        revoked = revoke_sequential_run_delegation(
            reserved,
            transitioned_at="2026-07-26T12:00:04Z",
        )
        quarantined = quarantine_sequential_run_delegation_outcome_unknown(
            revoked,
            expected_revision=3,
            operation_id=_id(10),
            transitioned_at="2026-07-26T12:00:05Z",
        )
        self.assertEqual(quarantined.state, SequentialRunDelegationState.QUARANTINED)
        self.assertEqual(quarantined.active_operation_id, _id(10))
        self.assertEqual(
            quarantined.terminal_reason,
            SequentialRunDelegationTerminalReason.COMPUTER_OUTCOME_UNKNOWN,
        )
        self.assertEqual(quarantined.terminal_at, "2026-07-26T12:00:05Z")
        with self.assertRaises(SequentialRunDelegationValidationError):
            clear_sequential_run_delegation_active_operation(
                quarantined,
                expected_revision=4,
                operation_id=_id(10),
                transitioned_at="2026-07-26T12:00:06Z",
            )

    def test_expected_revision_and_operation_identity_fail_closed(self) -> None:
        active = new_active_sequential_run_delegation(_scope())
        with self.assertRaises(SequentialRunDelegationValidationError):
            reserve_sequential_run_delegation_operation(
                active,
                expected_revision=2,
                operation_id=_id(10),
                transitioned_at="2026-07-26T12:00:03Z",
            )
        reserved = _reserved_delegation()
        with self.assertRaises(SequentialRunDelegationValidationError):
            clear_sequential_run_delegation_active_operation(
                reserved,
                expected_revision=2,
                operation_id=_id(99),
                transitioned_at="2026-07-26T12:00:04Z",
            )

    def test_intent_terminal_and_operation_are_exact_correlated_metadata(self) -> None:
        intent = _intent()
        intent_event_id = _id(50)
        operation = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=intent_event_id,
        )
        self.assertEqual(operation.state, SequentialRunComputerOperationState.INTENT_RECORDED)
        self.assertNotIn("executable", repr(intent.payload))
        response = ComputerExecutionResponse.from_payload(
            {
                "schema_version": 1,
                "outcome": "completed",
                "termination": {"kind": "exit_code", "code": 0},
                "stdout": {"data_base64": "", "byte_count": 0, "complete": True},
                "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        terminal = build_sequential_run_computer_execution_terminal(
            intent=intent,
            intent_event_id=intent_event_id,
            response=response,
            recorded_at="2026-07-26T12:00:04Z",
        )
        validate_sequential_run_computer_execution_terminal_intent(
            terminal,
            intent=intent,
            intent_event_id=intent_event_id,
        )
        terminal_operation = terminalize_sequential_run_computer_operation(
            operation,
            terminal=terminal,
            terminal_event_id=_id(51),
        )
        validate_sequential_run_computer_terminal_operation(
            terminal,
            operation=terminal_operation,
            terminal_event_id=_id(51),
        )
        self.assertEqual(
            terminal_operation.state,
            SequentialRunComputerOperationState.TERMINAL_RECORDED,
        )

        invalid_terminal = dict(terminal.payload)
        invalid_terminal["stdout_complete"] = False
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            SequentialRunComputerExecutionTerminal(invalid_terminal)
        invalid_operation = dict(terminal_operation.payload)
        invalid_operation["extra"] = "forbidden"
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            validate_sequential_run_computer_operation_record_payload(invalid_operation)

    def test_intent_rejects_a_binding_policy_digest_mismatch(self) -> None:
        value = dict(_intent().payload)
        value["binding"] = dict(value["binding"])
        value["binding"]["policy_digest"] = "sha256:" + ("f" * 64)
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            SequentialRunComputerExecutionIntent(value)

        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            build_sequential_run_computer_execution_intent(
                delegation=_reserved_delegation(),
                operation_id=_id(10),
                invocation_id=_id(15),
                job_id=_id(99),
                run_id=_id(21),
                move_id=_id(22),
                move_sequence=1,
                agent_binding_digest=_AGENT_BINDING_DIGEST,
                binding=_binding(),
                policy=_policy(),
                limits=_limits(),
                operation_request_commitment=("hmac-sha256:" + ("b" * 64)),
                recorded_at="2026-07-26T12:00:03Z",
            )

    def test_operation_record_requires_both_terminal_fields(self) -> None:
        operation = create_intent_sequential_run_computer_operation(
            intent=_intent(),
            intent_event_id=_id(50),
        )
        invalid = dict(operation.payload)
        invalid["state"] = "terminal_recorded"
        invalid["terminal_event_id"] = _id(51)
        with self.assertRaises(SequentialRunComputerExecutionValidationError):
            SequentialRunComputerOperationRecord(invalid)

    def test_operation_inspection_envelope_is_closed_metadata_only(self) -> None:
        intent = _intent()
        operation = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=_id(50),
        )
        intent_record = sequential_run_computer_operation_inspection_record(operation)
        incomplete = SequentialRunComputerOperationInspection(
            {
                "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
                "schema_version": 1,
                "operation_id": operation.operation_id,
                "validation_state": "incomplete",
                "reason_code": "operation_outcome_unknown",
                "record": intent_record,
            }
        )
        self.assertEqual(incomplete.record, intent_record)
        self.assertTrue(incomplete.record["resource_quarantined"])

        response = ComputerExecutionResponse.from_payload(
            {
                "schema_version": 1,
                "outcome": "completed",
                "termination": {"kind": "exit_code", "code": 0},
                "stdout": {"data_base64": "", "byte_count": 0, "complete": True},
                "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        terminal = build_sequential_run_computer_execution_terminal(
            intent=intent,
            intent_event_id=_id(50),
            response=response,
            recorded_at="2026-07-26T12:00:04Z",
        )
        terminal_operation = terminalize_sequential_run_computer_operation(
            operation,
            terminal=terminal,
            terminal_event_id=_id(51),
        )
        terminal_record = sequential_run_computer_operation_inspection_record(terminal_operation)
        valid = SequentialRunComputerOperationInspection(
            {
                "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
                "schema_version": 1,
                "operation_id": operation.operation_id,
                "validation_state": "valid",
                "reason_code": None,
                "record": terminal_record,
            }
        )
        self.assertFalse(valid.record["resource_quarantined"])
        self.assertNotIn("created_at", valid.record)
        self.assertNotIn("updated_at", valid.record)
        self.assertNotIn("executable", repr(valid.to_payload()))

        for state, reason in (
            ("invalid", "structural_invalid"),
            ("unavailable", "inspection_unavailable"),
        ):
            null_result = SequentialRunComputerOperationInspection(
                {
                    "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_INSPECTION_SCHEMA_ID,
                    "schema_version": 1,
                    "operation_id": operation.operation_id,
                    "validation_state": state,
                    "reason_code": reason,
                    "record": None,
                }
            )
            self.assertIsNone(null_result.record)

        invalid = dict(incomplete.to_payload())
        invalid["validation_state"] = "valid"
        with self.assertRaises(ValueError):
            SequentialRunComputerOperationInspection(invalid)
        invalid = dict(valid.to_payload())
        invalid["record"] = dict(valid.record)
        invalid["record"]["resource_quarantined"] = True
        with self.assertRaises(ValueError):
            SequentialRunComputerOperationInspection(invalid)


if __name__ == "__main__":
    unittest.main()
