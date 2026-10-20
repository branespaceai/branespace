from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegationScope,
    clear_sequential_run_delegation_active_operation,
    new_active_sequential_run_delegation,
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    sequential_run_computer_execution_relation_participants,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID,
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalPlan,
    SequentialComputerOperationApprovalState,
    SequentialComputerOperationApprovalValidationError,
    approve_sequential_computer_operation_approval,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    consume_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    expire_sequential_computer_operation_approval,
    invalidate_sequential_computer_operation_approval,
    new_prepared_sequential_computer_operation_approval,
    sequential_computer_operation_approval_expires_at,
    sequential_computer_operation_approval_fingerprint,
    sequential_computer_operation_approval_plan_commitment,
    sequential_computer_operation_approval_plan_commitment_matches,
    validate_sequential_computer_operation_approval_for_t1,
    validate_sequential_computer_operation_approval_packet_record,
    validate_sequential_computer_operation_approval_plan_delegation,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PRESENTER_NONCE = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"
_REQUEST_COMMITMENT = "hmac-sha256:df190e330bdad63d8db1585bc4eb8927de01793d848e9c06e92f399d608dea2c"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_DIGEST = "sha256:" + ("1" * 64)
_OTHER_DIGEST = "sha256:" + ("2" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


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


def _delegation(*, expires_at: str = "2026-07-26T12:10:02Z"):
    scope = SequentialRunDelegationScope(
        {
            "schema_id": "computer.execute.run_delegation_scope.v1",
            "schema_version": 1,
            "delegation_id": _id(11),
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "command_origin": "local.cli",
            "authority_scope": "app_home:/tmp/brane",
            "challenge_id": _id(1),
            "invocation_id": _id(15),
            "job_id": _id(20),
            "run_id": _id(21),
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "agent_binding_digest": _DIGEST,
            "computer_binding_digest": _OTHER_DIGEST,
            "physical_resource_lock_id": _DIGEST,
            "principal_digest": _OTHER_DIGEST,
            "policy_digest": _DIGEST,
            "limits_digest": _OTHER_DIGEST,
            "predicate_count": 2,
            "plan_commitment": _PLAN_COMMITMENT,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "allowance_total": 2,
            "concurrency": 1,
            "issued_at": "2026-07-26T12:00:00Z",
            "approved_at": "2026-07-26T12:00:01Z",
            "consumed_at": "2026-07-26T12:00:02Z",
            "expires_at": expires_at,
        }
    )
    return new_active_sequential_run_delegation(scope)


def _cli_plan(delegation=None):
    delegation = delegation or _delegation()
    ordinal = delegation.next_allowance_ordinal
    return build_sequential_computer_operation_approval_plan(
        delegation=delegation,
        approval_id=_id(12),
        worker_generation_id=_id(13),
        callback_ordinal=ordinal,
        predicate_ordinal=1,
        operation_id=_id(10),
        operation_request_commitment=sequential_run_computer_operation_request_commitment(
            challenge_token=_TOKEN,
            operation_id=_id(10),
            delegation_id=_id(11),
            allowance_ordinal=ordinal,
            request=_request(),
        ),
        resource_reference=_id(5),
        presenter_session_id=None,
        presenter_nonce=_PRESENTER_NONCE,
        issued_at="2026-07-26T12:01:00Z",
        request=_request(),
    )


def _prepared():
    packet = build_sequential_computer_operation_approval_packet(
        _cli_plan(),
        challenge_token=_TOKEN,
    )
    return packet, new_prepared_sequential_computer_operation_approval(
        packet,
        challenge_token=_TOKEN,
        delegation=_delegation(),
    )


def _fixed_web_plan() -> SequentialComputerOperationApprovalPlan:
    return SequentialComputerOperationApprovalPlan(
        {
            "schema_id": SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "approval_id": _id(12),
            "invocation_id": _id(15),
            "job_id": _id(20),
            "run_id": _id(21),
            "delegation_id": _id(11),
            "worker_generation_id": _id(13),
            "callback_ordinal": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation",
            "expected_delegation_revision": 1,
            "operation_id": _id(10),
            "prospective_allowance_ordinal": 1,
            "operation_request_commitment": _REQUEST_COMMITMENT,
            "resource_reference": _id(5),
            "principal_class": "current_user",
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "presenter_session_id": _id(14),
            "presenter_nonce": _PRESENTER_NONCE,
            "issued_at": "2026-07-26T12:01:00Z",
            "expires_at": "2026-07-26T12:02:00Z",
            "request": _request().payload,
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


class SequentialComputerOperationApprovalTests(unittest.TestCase):
    def test_per_operation_approval_accepts_the_42nd_exact_allowance(self) -> None:
        scope = SequentialRunDelegationScope({**_delegation().scope.payload, "allowance_total": 42})
        delegation = new_active_sequential_run_delegation(scope)
        for ordinal in range(1, 42):
            operation_id = _id(1000 + ordinal)
            delegation = reserve_sequential_run_delegation_operation(
                delegation,
                expected_revision=delegation.revision,
                operation_id=operation_id,
                transitioned_at="2026-07-26T12:00:03Z",
            )
            delegation = clear_sequential_run_delegation_active_operation(
                delegation,
                expected_revision=delegation.revision,
                operation_id=operation_id,
                transitioned_at="2026-07-26T12:00:03Z",
            )
        plan = _cli_plan(delegation)
        self.assertEqual(plan.payload["prospective_allowance_ordinal"], 42)
        packet = build_sequential_computer_operation_approval_packet(plan, challenge_token=_TOKEN)
        prepared = new_prepared_sequential_computer_operation_approval(
            packet, challenge_token=_TOKEN, delegation=delegation
        )
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        validate_sequential_computer_operation_approval_for_t1(
            approved,
            packet=packet,
            delegation=delegation,
            challenge_token=_TOKEN,
            observed_at="2026-07-26T12:03:00Z",
        )
        consumed = consume_sequential_computer_operation_approval(
            approved, transitioned_at="2026-07-26T12:03:00Z"
        )
        self.assertEqual(consumed.payload["prospective_allowance_ordinal"], 42)
        self.assertEqual(
            SequentialComputerOperationApproval(consumed.payload).payload,
            consumed.payload,
        )

    def test_fixed_approval_plan_commitment_and_fingerprint(self) -> None:
        plan = _fixed_web_plan()
        expected = "hmac-sha256:44d7a34603ab9fb4e824a9bde4b5051e0238a2e56526f0272199b07df623d509"
        self.assertEqual(
            sequential_computer_operation_approval_plan_commitment(
                plan,
                challenge_token=_TOKEN,
            ),
            expected,
        )
        self.assertEqual(
            sequential_computer_operation_approval_fingerprint(expected),
            "44d7a34603ab9fb4",
        )
        self.assertTrue(
            sequential_computer_operation_approval_plan_commitment_matches(
                plan,
                challenge_token=_TOKEN,
                approval_plan_commitment=expected,
            )
        )
        self.assertFalse(
            sequential_computer_operation_approval_plan_commitment_matches(
                plan,
                challenge_token=_TOKEN,
                approval_plan_commitment="hmac-sha256:" + ("0" * 64),
            )
        )

    def test_t0_plan_is_exact_unreserved_and_delegation_correlated(self) -> None:
        delegation = _delegation()
        plan = _cli_plan()
        self.assertEqual(plan.payload["expected_delegation_revision"], 1)
        self.assertEqual(plan.payload["prospective_allowance_ordinal"], 1)
        self.assertEqual(plan.payload["expires_at"], "2026-07-26T12:06:00Z")
        self.assertEqual(delegation.allowance_reserved, 0)
        self.assertIsNone(delegation.active_operation_id)
        validate_sequential_computer_operation_approval_plan_delegation(
            plan,
            delegation=delegation,
        )

        invalid = dict(plan.payload)
        invalid["extra"] = "forbidden"
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            SequentialComputerOperationApprovalPlan(
                invalid,
                contract_id=plan.contract_id,
            )
        invalid_lifetime = dict(plan.payload)
        invalid_lifetime["expires_at"] = "2026-07-26T12:06:01Z"
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            SequentialComputerOperationApprovalPlan(
                invalid_lifetime,
                contract_id=plan.contract_id,
            )

    def test_expiry_is_exact_minimum_and_requires_a_live_second(self) -> None:
        self.assertEqual(
            sequential_computer_operation_approval_expires_at(
                issued_at="2026-07-26T12:01:00Z",
                delegation_expires_at="2026-07-26T12:10:00Z",
            ),
            "2026-07-26T12:06:00Z",
        )
        self.assertEqual(
            sequential_computer_operation_approval_expires_at(
                issued_at="2026-07-26T12:01:00Z",
                delegation_expires_at="2026-07-26T12:04:00Z",
                presenter_session_expires_at="2026-07-26T12:03:00Z",
            ),
            "2026-07-26T12:03:00Z",
        )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            sequential_computer_operation_approval_expires_at(
                issued_at="2026-07-26T12:01:00Z",
                delegation_expires_at="2026-07-26T12:01:00Z",
            )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            build_sequential_computer_operation_approval_plan(
                delegation=_delegation(),
                approval_id=_id(12),
                worker_generation_id=_id(13),
                callback_ordinal=1,
                predicate_ordinal=1,
                operation_id=_id(10),
                operation_request_commitment=_REQUEST_COMMITMENT,
                resource_reference=_id(5),
                presenter_session_id=_id(14),
                presenter_nonce=_PRESENTER_NONCE,
                issued_at="2026-07-26T12:01:00Z",
                request=_request(),
            )

    def test_packet_and_durable_record_are_exactly_correlated_and_content_free(self) -> None:
        packet, approval = _prepared()
        validate_sequential_computer_operation_approval_packet_record(
            approval,
            packet=packet,
        )
        self.assertEqual(approval.state, SequentialComputerOperationApprovalState.PREPARED)
        self.assertNotIn("request", approval.payload)
        self.assertNotIn("executable", repr(approval.payload))
        self.assertNotIn("challenge_token", packet.payload)
        self.assertEqual(
            approval.payload["fingerprint"],
            packet.fingerprint,
        )

        mismatched = dict(approval.payload)
        mismatched["worker_generation_id"] = _id(99)
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            validate_sequential_computer_operation_approval_packet_record(
                SequentialComputerOperationApproval(mismatched),
                packet=packet,
            )

        forged = SequentialComputerOperationApprovalPacket(
            plan=packet.plan,
            approval_plan_commitment="hmac-sha256:" + ("0" * 64),
            fingerprint="0" * 16,
        )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            new_prepared_sequential_computer_operation_approval(
                forged,
                challenge_token=_TOKEN,
                delegation=_delegation(),
            )

    def test_approval_and_consumption_are_one_use_and_unexpired(self) -> None:
        packet, prepared = _prepared()
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        self.assertEqual(approved.state, SequentialComputerOperationApprovalState.APPROVED)
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            approve_sequential_computer_operation_approval(
                approved,
                approval_id=approved.approval_id,
                approval_plan_commitment=packet.approval_plan_commitment,
                presenter_nonce=packet.plan.payload["presenter_nonce"],
                transitioned_at="2026-07-26T12:02:01Z",
            )
        consumed = consume_sequential_computer_operation_approval(
            approved,
            transitioned_at="2026-07-26T12:03:00Z",
        )
        self.assertEqual(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(consumed.payload["approved_at"], "2026-07-26T12:02:00Z")
        self.assertEqual(consumed.payload["consumed_at"], "2026-07-26T12:03:00Z")
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            consume_sequential_computer_operation_approval(
                consumed,
                transitioned_at="2026-07-26T12:03:01Z",
            )

    def test_decision_mismatch_does_not_mutate_or_consume_nonce(self) -> None:
        packet, prepared = _prepared()
        snapshot = prepared.payload
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            approve_sequential_computer_operation_approval(
                prepared,
                approval_id=prepared.approval_id,
                approval_plan_commitment="hmac-sha256:" + ("0" * 64),
                presenter_nonce=packet.plan.payload["presenter_nonce"],
                transitioned_at="2026-07-26T12:02:00Z",
            )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            approve_sequential_computer_operation_approval(
                prepared,
                approval_id=prepared.approval_id,
                approval_plan_commitment=packet.approval_plan_commitment,
                presenter_nonce="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                transitioned_at="2026-07-26T12:02:00Z",
            )
        self.assertIs(prepared.payload, snapshot)
        denied = deny_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        self.assertEqual(
            denied.invalidation_code,
            SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED,
        )

    def test_expiry_and_host_invalidation_preserve_approved_at(self) -> None:
        packet, prepared = _prepared()
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            expire_sequential_computer_operation_approval(
                prepared,
                transitioned_at="2026-07-26T12:05:59Z",
            )
        expired = expire_sequential_computer_operation_approval(
            prepared,
            transitioned_at="2026-07-26T12:06:00Z",
        )
        self.assertEqual(expired.state, SequentialComputerOperationApprovalState.EXPIRED)
        self.assertIsNone(expired.payload["approved_at"])

        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        expired_after_approval = expire_sequential_computer_operation_approval(
            approved,
            transitioned_at="2026-07-26T12:06:00Z",
        )
        self.assertEqual(
            expired_after_approval.payload["approved_at"],
            "2026-07-26T12:02:00Z",
        )
        invalidated = invalidate_sequential_computer_operation_approval(
            approved,
            invalidation_code=(SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED),
            transitioned_at="2026-07-26T12:03:00Z",
        )
        self.assertEqual(
            invalidated.invalidation_code,
            SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED,
        )
        self.assertEqual(invalidated.payload["approved_at"], "2026-07-26T12:02:00Z")
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            invalidate_sequential_computer_operation_approval(
                prepared,
                invalidation_code=(
                    SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED
                ),
                transitioned_at="2026-07-26T12:02:00Z",
            )

    def test_t1_requires_approved_packet_and_unchanged_delegation(self) -> None:
        packet, prepared = _prepared()
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        validate_sequential_computer_operation_approval_for_t1(
            approved,
            packet=packet,
            delegation=_delegation(),
            challenge_token=_TOKEN,
            observed_at="2026-07-26T12:03:00Z",
        )
        changed = reserve_sequential_run_delegation_operation(
            _delegation(),
            expected_revision=1,
            operation_id=_id(99),
            transitioned_at="2026-07-26T12:02:30Z",
        )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            validate_sequential_computer_operation_approval_for_t1(
                approved,
                packet=packet,
                delegation=changed,
                challenge_token=_TOKEN,
                observed_at="2026-07-26T12:03:00Z",
            )
        with self.assertRaises(SequentialComputerOperationApprovalValidationError):
            validate_sequential_computer_operation_approval_for_t1(
                prepared,
                packet=packet,
                delegation=_delegation(),
                challenge_token=_TOKEN,
                observed_at="2026-07-26T12:03:00Z",
            )

    def test_relation_helper_has_the_exact_three_participant_contract(self) -> None:
        participants = sequential_run_computer_execution_relation_participants(
            move_id=_id(30),
            intent_event_id=_id(31),
            terminal_event_id=_id(32),
        )
        self.assertEqual(
            [(item.position, item.role, item.target_type) for item in participants],
            [
                (1, "move", RelationTargetType.MOVE),
                (2, "computer_execution_intent_event", RelationTargetType.EVENT),
                (3, "computer_execution_terminal_event", RelationTargetType.EVENT),
            ],
        )


if __name__ == "__main__":
    unittest.main()
