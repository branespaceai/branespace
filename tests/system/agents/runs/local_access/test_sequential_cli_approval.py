from __future__ import annotations

import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.main import main
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    new_sequential_run_approval_decision_result,
)

STORAGE_PROVIDER = object()

CHALLENGE_ID = "00000000-0000-4000-8000-000000000701"
PRIVATE_PACKET = "PRIVATE_CHALLENGE_PACKET_AND_TOKEN"
PRIVATE_ERROR = "PRIVATE_APPROVAL_EXCEPTION_DETAIL"
_APPROVE_SERVICE = (
    "branespace.app.cli.sequential.sequential_agent_runs."
    "approve_sequential_run_challenge_from_local_controlling_terminal"
)


class SequentialAgentRunApprovalCliTests(unittest.TestCase):
    def test_known_terminal_results_are_canonical_and_only_approval_succeeds(self) -> None:
        cases = (
            (SequentialRunApprovalDecisionResultState.APPROVED, 0),
            (SequentialRunApprovalDecisionResultState.DENIED, 1),
            (SequentialRunApprovalDecisionResultState.EXPIRED, 1),
            (SequentialRunApprovalDecisionResultState.ALREADY_DECIDED, 1),
        )
        for state, expected_code in cases:
            with self.subTest(state=state.value):
                result = new_sequential_run_approval_decision_result(
                    challenge_id=CHALLENGE_ID,
                    state=state,
                )
                with (
                    patch(_APPROVE_SERVICE, return_value=result) as approve,
                    patch("sys.stdin", _ForbiddenStdin()),
                ):
                    code, stdout, stderr = _run_cli(
                        [
                            "agent-runs",
                            "sequential-approve",
                            "--home",
                            "/tmp/sequential-approval-home",
                        ]
                    )

                self.assertEqual(code, expected_code)
                self.assertEqual(stderr, "")
                self.assertEqual(stdout, _expected_output(state))
                self.assertEqual(
                    json.loads(stdout),
                    {
                        "schema_id": "agent.run.approval_decision_result.v1",
                        "schema_version": 1,
                        "challenge_id": CHALLENGE_ID,
                        "state": state.value,
                    },
                )
                self.assertNotIn("token", stdout)
                self.assertNotIn("packet", stdout)
                approve.assert_called_once_with(
                    home=Path("/tmp/sequential-approval-home"), storage_provider=STORAGE_PROVIDER
                )

    def test_uncertain_results_are_canonical_and_nonzero(self) -> None:
        states = (
            SequentialRunApprovalDecisionResultState.UNAVAILABLE,
            SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        )
        for state in states:
            with self.subTest(state=state.value):
                result = new_sequential_run_approval_decision_result(
                    challenge_id=CHALLENGE_ID,
                    state=state,
                )
                with patch(_APPROVE_SERVICE, return_value=result):
                    code, stdout, stderr = _run_cli(["agent-runs", "sequential-approve"])

                self.assertEqual(code, 1)
                self.assertEqual(stderr, "")
                self.assertEqual(stdout, _expected_output(state))
                self.assertNotIn(PRIVATE_PACKET, stdout)

    def test_missing_invalid_and_raised_results_fail_without_private_output(self) -> None:
        cases = (
            {"return_value": None},
            {"return_value": object()},
            {"side_effect": RuntimeError(PRIVATE_ERROR)},
            {"side_effect": KeyboardInterrupt(PRIVATE_ERROR)},
        )
        for service_behavior in cases:
            with self.subTest(service_behavior=tuple(service_behavior)):
                with patch(_APPROVE_SERVICE, **service_behavior):
                    code, stdout, stderr = _run_cli(["agent-runs", "sequential-approve"])

                self.assertEqual(code, 1)
                self.assertEqual(stdout, "")
                self.assertEqual(
                    stderr,
                    "Sequential agent run approval is unavailable.\n",
                )
                self.assertNotIn(PRIVATE_ERROR, stderr)
                self.assertNotIn(PRIVATE_PACKET, stderr)

    def test_packet_or_token_cannot_be_supplied_through_argv(self) -> None:
        with patch(_APPROVE_SERVICE) as approve:
            code, stdout, stderr = _run_cli(
                [
                    "agent-runs",
                    "sequential-approve",
                    "--home",
                    "/tmp/home",
                    PRIVATE_PACKET,
                ]
            )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr,
            "branespace: error: unrecognized arguments for sensitive command.\n",
        )
        self.assertNotIn(PRIVATE_PACKET, stderr)
        approve.assert_not_called()


class _ForbiddenStdin:
    @property
    def buffer(self) -> object:
        raise AssertionError("sequential approval must not read stdin bytes")

    def read(self, *args: object, **kwargs: object) -> str:
        del args, kwargs
        raise AssertionError("sequential approval must not read stdin text")


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    selected = SimpleNamespace(conversation_storage=lambda: STORAGE_PROVIDER, close=Mock())
    with (
        patch("sys.stdout", stdout),
        patch("sys.stderr", stderr),
        patch("branespace.app.cli.main.select_core_storage", return_value=selected),
        patch(
            "branespace.app.cli.sequential.sequential_agent_runs.select_core_storage",
            return_value=selected,
        ),
    ):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


def _expected_output(state: SequentialRunApprovalDecisionResultState) -> str:
    return (
        f'{{"challenge_id":"{CHALLENGE_ID}",'
        '"schema_id":"agent.run.approval_decision_result.v1",'
        f'"schema_version":1,"state":"{state.value}"}}\n'
    )


if __name__ == "__main__":
    unittest.main()
