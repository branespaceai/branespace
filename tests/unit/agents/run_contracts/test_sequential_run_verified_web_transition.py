from __future__ import annotations

import unittest
from inspect import signature

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeValidationError,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    decide_sequential_run_challenge_verified_web,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from tests.unit.agents.run_contracts.test_sequential_run_challenges import (
    _DIGEST_2,
    _fixture,
    _id,
)


def _web_fixture():
    cli_packet, cli_plan, _, _ = _fixture()
    presenter_session_id = _id(14)
    prepare_payload = dict(cli_packet.prepare_request.payload)
    prepare_payload["presenter_session_id"] = presenter_session_id
    prepare_request = SequentialRunPrepareRequest(prepare_payload)
    packet = new_sequential_run_challenge_packet(
        challenge_id=cli_packet.challenge_id,
        safe_computer_resource_descriptor=cli_packet.safe_computer_resource_descriptor,
        prepare_request=prepare_request,
        challenge_token=cli_packet.challenge_token,
    )
    plan_payload = dict(cli_plan.payload)
    plan_payload.update(
        {
            "command_origin": "local.http",
            "presenter_id": SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            "approval_method": SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            "presenter_session_id": presenter_session_id,
        }
    )
    prepare_result = build_sequential_run_prepare_result(
        packet,
        SequentialRunDisplayedPlan(plan_payload),
    )
    challenge = new_prepared_sequential_run_challenge(
        prepare_result,
        physical_resource_lock_id=_DIGEST_2,
    )
    return prepare_result, challenge


def _http_cli_presenter_fixture():
    cli_packet, cli_plan, _, _ = _fixture()
    plan_payload = dict(cli_plan.payload)
    plan_payload.update(
        {
            "command_origin": "local.http",
            "presenter_id": SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            "approval_method": SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        }
    )
    prepare_result = build_sequential_run_prepare_result(
        cli_packet,
        SequentialRunDisplayedPlan(plan_payload),
    )
    challenge = new_prepared_sequential_run_challenge(
        prepare_result,
        physical_resource_lock_id=_DIGEST_2,
    )
    return prepare_result, challenge


class SequentialRunVerifiedWebTransitionTests(unittest.TestCase):
    def test_transition_surface_contains_no_presenter_proof_or_session_authority(self) -> None:
        self.assertEqual(
            tuple(signature(decide_sequential_run_challenge_verified_web).parameters),
            ("challenge", "prepare_result", "decision", "transitioned_at"),
        )

    def test_exact_approve_transitions_correlated_web_challenge(self) -> None:
        prepare_result, prepared = _web_fixture()

        approved = decide_sequential_run_challenge_verified_web(
            prepared,
            prepare_result=prepare_result,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            transitioned_at="2026-07-26T12:00:01Z",
        )

        self.assertEqual(approved.state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(approved.payload["approved_at"], "2026-07-26T12:00:01Z")
        self.assertIsNone(approved.invalidation_code)
        self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)

    def test_exact_deny_invalidates_as_presenter_denied(self) -> None:
        prepare_result, prepared = _web_fixture()

        denied = decide_sequential_run_challenge_verified_web(
            prepared,
            prepare_result=prepare_result,
            decision=SequentialRunApprovalDecisionValue.DENY,
            transitioned_at="2026-07-26T12:00:01Z",
        )

        self.assertEqual(denied.state, SequentialRunSupervisedChallengeState.INVALIDATED)
        self.assertEqual(
            denied.invalidation_code,
            SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )
        self.assertIsNone(denied.payload["approved_at"])
        self.assertIsNone(denied.payload["job_id"])

    def test_non_web_presenter_and_non_enum_decision_reject(self) -> None:
        prepare_result, prepared = _http_cli_presenter_fixture()
        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                prepared,
                prepare_result=prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:01Z",
            )

        web_result, web_prepared = _web_fixture()
        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                web_prepared,
                prepare_result=web_result,
                decision="approve",  # type: ignore[arg-type]
                transitioned_at="2026-07-26T12:00:01Z",
            )

    def test_mismatched_session_and_noncanonical_time_reject_without_transition(self) -> None:
        prepare_result, prepared = _web_fixture()
        mismatched_payload = dict(prepared.payload)
        mismatched_payload["presenter_session_id"] = _id(15)
        mismatched = SequentialRunSupervisedChallenge(mismatched_payload)

        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                mismatched,
                prepare_result=prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:01Z",
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                prepared,
                prepare_result=prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:01.000Z",
            )
        self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)

    def test_only_exact_current_prepared_state_and_prepare_result_are_admitted(self) -> None:
        prepare_result, prepared = _web_fixture()
        approved = decide_sequential_run_challenge_verified_web(
            prepared,
            prepare_result=prepare_result,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            transitioned_at="2026-07-26T12:00:01Z",
        )

        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                approved,
                prepare_result=prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:02Z",
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            decide_sequential_run_challenge_verified_web(
                prepared,
                prepare_result=prepare_result.to_transport_payload(),  # type: ignore[arg-type]
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:01Z",
            )


if __name__ == "__main__":
    unittest.main()
