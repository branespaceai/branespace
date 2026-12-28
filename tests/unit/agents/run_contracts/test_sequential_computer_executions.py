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
    new_active_sequential_run_delegation,
    quarantine_sequential_run_delegation_outcome_unknown,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerLimits,
    build_sequential_run_computer_execution_intent,
    seal_sequential_run_computer_policy,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from tests.support.computer.supervision.direct import _request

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


if __name__ == "__main__":
    unittest.main()
