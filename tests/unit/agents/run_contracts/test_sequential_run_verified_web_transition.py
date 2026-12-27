from __future__ import annotations

import unittest
from inspect import signature

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeValidationError,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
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


def _decide(
    challenge: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    *,
    transitioned_at: str = "2026-07-26T12:00:01Z",
) -> SequentialRunSupervisedChallenge:
    return decide_sequential_run_challenge_verified_web(
        challenge, prepare_result=prepare_result, decision=decision, transitioned_at=transitioned_at
    )


class SequentialRunVerifiedWebTransitionTests(unittest.TestCase):
    def test_transition_surface_contains_no_presenter_proof_or_session_authority(self) -> None:
        self.assertEqual(
            tuple(signature(decide_sequential_run_challenge_verified_web).parameters),
            ("challenge", "prepare_result", "decision", "transitioned_at"),
        )

    def test_verified_web_decisions_preserve_the_prepared_challenge(self) -> None:
        result, prepared = _web_fixture()
        with self.subTest(decision="approve"):
            approved = _decide(prepared, result, SequentialRunApprovalDecisionValue.APPROVE)
            self.assertEqual(approved.state, SequentialRunSupervisedChallengeState.APPROVED)
            self.assertEqual(approved.payload["approved_at"], "2026-07-26T12:00:01Z")
            self.assertIsNone(approved.invalidation_code)
            self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)

        with self.subTest(decision="deny"):
            denied = _decide(prepared, result, SequentialRunApprovalDecisionValue.DENY)
            self.assertEqual(denied.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertEqual(
                denied.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )
            self.assertIsNone(denied.payload["approved_at"])
            self.assertIsNone(denied.payload["job_id"])
            self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)

    def test_verified_web_rejects_unmatched_or_inexact_inputs(self) -> None:
        result, prepared = _web_fixture()
        approve = SequentialRunApprovalDecisionValue.APPROVE
        cli_result, cli_prepared = _http_cli_presenter_fixture()
        mismatched = SequentialRunSupervisedChallenge(
            {**prepared.payload, "presenter_session_id": _id(15)}
        )
        error = SequentialRunChallengeValidationError
        with self.subTest(case="CLI presenter"), self.assertRaises(error):
            _decide(cli_prepared, cli_result, approve)
        with self.subTest(case="non-enum decision"), self.assertRaises(error):
            _decide(prepared, result, "approve")  # type: ignore[arg-type]
        with self.subTest(case="mismatched session"), self.assertRaises(error):
            _decide(mismatched, result, approve)
        with self.subTest(case="noncanonical time"), self.assertRaises(error):
            _decide(prepared, result, approve, transitioned_at="2026-07-26T12:00:01.000Z")
        self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)

        approved = _decide(prepared, result, approve)
        with self.subTest(case="already approved"), self.assertRaises(error):
            _decide(approved, result, approve, transitioned_at="2026-07-26T12:00:02Z")
        with self.subTest(case="raw prepare result"), self.assertRaises(error):
            _decide(prepared, result.to_transport_payload(), approve)  # type: ignore[arg-type]
        self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)


if __name__ == "__main__":
    unittest.main()
