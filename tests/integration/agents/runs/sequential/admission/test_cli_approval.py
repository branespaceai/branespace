from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import (
    cli_approval as cli_approval,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as challenge_persistence,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval import (
    approve_sequential_run_challenge_from_local_controlling_terminal,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    TRUSTED_SEQUENTIAL_RUN_WARNING,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES,
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _AFTER_APPROVAL,
    _CWD,
    _EXPIRES,
    _GOAL,
    _TOKEN,
    _assert_no_lifecycle,
    _Fixture,
    _lifecycle_counts,
    _prepared_fixture,
)


class SequentialAgentCliApprovalTests(unittest.TestCase):
    def test_approval_applies_only_the_durable_cas(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _PacketApprovalTerminal(fixture, approve=True)

            with (
                self.assertNoLogs(level="DEBUG"),
                patch(
                    "branespace.app.services.extensions.runtime.load_and_mount_plugin_runtime",
                    side_effect=AssertionError("runtime mount is forbidden"),
                ) as runtime_mount,
            ):
                result = _approve(fixture, terminal)

            self.assertIs(
                result.state,
                SequentialRunApprovalDecisionResultState.APPROVED,
            )
            self.assertEqual(
                repr(result),
                "<SequentialRunApprovalDecisionResult state=approved>",
            )
            self.assertEqual(
                set(result.payload),
                {"schema_id", "schema_version", "challenge_id", "state"},
            )
            for forbidden in (_TOKEN, _GOAL, _CWD):
                self.assertNotIn(forbidden, repr(result))
                self.assertNotIn(forbidden, str(result))
            runtime_mount.assert_not_called()
            self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 1))
            durable = _durable(fixture)
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)
            _assert_no_lifecycle(self, fixture.app_home)

    def test_wrong_phrase_denies_without_lifecycle_or_runtime_mount(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _PacketApprovalTerminal(fixture, approve=False)

            with patch(
                "branespace.app.services.extensions.runtime.load_and_mount_plugin_runtime",
                side_effect=AssertionError("runtime mount is forbidden"),
            ) as runtime_mount:
                result = _approve(fixture, terminal)

            self.assertIs(
                result.state,
                SequentialRunApprovalDecisionResultState.DENIED,
            )
            durable = _durable(fixture)
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertIs(
                durable.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )
            self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 1))
            runtime_mount.assert_not_called()
            _assert_no_lifecycle(self, fixture.app_home)

    def test_stale_and_reused_packets_never_present_twice(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            stale = _prepared_fixture(Path(tmpdir) / "stale", resources=resources)
            stale_terminal = _PacketApprovalTerminal(stale, approve=True)
            stale_result = _approve(stale, stale_terminal, timestamp=_EXPIRES)
            self.assertIs(
                stale_result.state,
                SequentialRunApprovalDecisionResultState.EXPIRED,
            )
            self.assertEqual(
                (stale_terminal.read_calls, stale_terminal.present_calls),
                (1, 0),
            )
            _assert_no_lifecycle(self, stale.app_home)

            reused = _prepared_fixture(Path(tmpdir) / "reused", resources=resources)
            first = _approve(reused, _PacketApprovalTerminal(reused, approve=True))
            self.assertIs(first.state, SequentialRunApprovalDecisionResultState.APPROVED)
            replay_terminal = _PacketApprovalTerminal(reused, approve=True)
            replay = _approve(reused, replay_terminal)
            self.assertIs(
                replay.state,
                SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
            )
            self.assertEqual(
                (replay_terminal.read_calls, replay_terminal.present_calls),
                (1, 0),
            )
            _assert_no_lifecycle(self, reused.app_home)

    def test_malformed_and_oversize_packets_leave_row_unchanged(self) -> None:
        packet_cases = (
            b'{"schema_id":1,"schema_id":2}',
            _TOKEN.encode("ascii") + b" ",
            b"x" * (SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES + 1),
        )
        for index, packet_bytes in enumerate(packet_cases):
            with (
                self.subTest(index=index),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as resources,
            ):
                fixture = _prepared_fixture(Path(tmpdir), resources=resources)
                terminal = _PacketApprovalTerminal(
                    fixture,
                    approve=True,
                    packet_bytes=packet_bytes,
                )

                result = _approve(fixture, terminal)

                self.assertIsNone(result)
                self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 0))
                self.assertIs(
                    _durable(fixture).state,
                    SequentialRunSupervisedChallengeState.PREPARED,
                )
                _assert_no_lifecycle(self, fixture.app_home)

    def test_row_packet_mismatch_leaves_row_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            payload = _packet_payload(fixture)
            prepare_request = dict(payload["prepare_request"])
            prepare_request["model_id"] = "mismatched-model"
            payload["prepare_request"] = prepare_request
            terminal = _PacketApprovalTerminal(
                fixture,
                approve=True,
                packet_bytes=canonical_json_bytes(payload),
            )

            result = _approve(fixture, terminal)

            self.assertIs(
                result.state,
                SequentialRunApprovalDecisionResultState.UNAVAILABLE,
            )
            self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 0))
            self.assertIs(
                _durable(fixture).state,
                SequentialRunSupervisedChallengeState.PREPARED,
            )
            _assert_no_lifecycle(self, fixture.app_home)

    def test_post_commit_uncertainty_never_retries_or_launches(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _PacketApprovalTerminal(fixture, approve=True)
            apply_decision = cli_approval.apply_cli_sequential_run_challenge_decision_with_receipt

            def commit_then_hide_receipt(**values: object):
                apply_decision(**values)
                raise SequentialRunInitialChallengePersistenceOutcomeUnknownError

            with patch.object(
                cli_approval,
                "apply_cli_sequential_run_challenge_decision_with_receipt",
                side_effect=commit_then_hide_receipt,
            ):
                result = _approve(fixture, terminal)

            self.assertIs(
                result.state,
                SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
            )
            self.assertIs(
                _durable(fixture).state,
                SequentialRunSupervisedChallengeState.APPROVED,
            )
            replay_terminal = _PacketApprovalTerminal(fixture, approve=True)
            replay = _approve(fixture, replay_terminal)
            self.assertIs(
                replay.state,
                SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
            )
            self.assertEqual(
                (replay_terminal.read_calls, replay_terminal.present_calls),
                (1, 0),
            )
            _assert_no_lifecycle(self, fixture.app_home)

    def test_post_presentation_cas_loser_reports_already_decided(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _prepared_fixture(Path(tmpdir), resources=resources)
            terminal = _PacketApprovalTerminal(fixture, approve=True)
            apply_decision = cli_approval.apply_cli_sequential_run_challenge_decision_with_receipt

            def another_presenter_wins_first(**values: object):
                first = apply_decision(**values)
                self.assertTrue(first.applied)
                second = apply_decision(**values)
                self.assertFalse(second.applied)
                return second

            with patch.object(
                cli_approval,
                "apply_cli_sequential_run_challenge_decision_with_receipt",
                side_effect=another_presenter_wins_first,
            ):
                result = _approve(fixture, terminal)

            self.assertIsInstance(result, SequentialRunApprovalDecisionResult)
            self.assertIs(
                result.state,
                SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
            )
            self.assertIs(
                _durable(fixture).state,
                SequentialRunSupervisedChallengeState.APPROVED,
            )
            self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 1))
            _assert_no_lifecycle(self, fixture.app_home)


class _PacketApprovalTerminal:
    def __init__(
        self,
        fixture: _Fixture,
        *,
        approve: bool,
        packet_bytes: bytes | None = None,
    ) -> None:
        self._fixture = fixture
        self._approve = approve
        self._packet_bytes = (
            canonical_json_bytes(_packet_payload(fixture)) if packet_bytes is None else packet_bytes
        )
        self.read_calls = 0
        self.present_calls = 0

    def __enter__(self) -> _PacketApprovalTerminal:
        return self

    def __exit__(self, *values: object) -> None:
        del values

    def read_hidden_sequential_run_challenge_packet(self) -> bytes:
        self.read_calls += 1
        return self._packet_bytes

    def present_and_confirm(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.present_calls += 1
        with closing(
            connect_existing_database(database_path(self._fixture.app_home))
        ) as connection:
            if _lifecycle_counts(connection) != (0, 0, 0, 0):
                raise AssertionError("out-of-process approval observed a lifecycle.")
        if TRUSTED_SEQUENTIAL_RUN_WARNING.encode("ascii") not in display_bytes:
            raise AssertionError("presenter warning is missing.")
        if _GOAL.encode("ascii") not in display_bytes:
            raise AssertionError("goal block is missing from the display.")
        if _CWD.encode("ascii") not in display_bytes:
            raise AssertionError("computer cwd is missing from the display.")
        if _TOKEN.encode("ascii") in display_bytes or b"challenge_token" in display_bytes:
            raise AssertionError("challenge token leaked into the display.")
        if not expected_phrase.startswith(b"run ") or len(expected_phrase) != 20:
            raise AssertionError("approval phrase is not exact.")
        return self._approve


def _packet_payload(fixture: _Fixture) -> dict[str, object]:
    custody = fixture.prepared.token_custody
    if custody is None:
        raise AssertionError("prepared fixture has no token custody.")
    return dict(custody.prepare_result.challenge_packet.to_transport_payload())


def _approve(
    fixture: _Fixture,
    terminal: _PacketApprovalTerminal,
    *,
    timestamp: str = _AFTER_APPROVAL,
):
    with (
        patch.object(
            cli_approval,
            "open_local_computer_execution_controlling_terminal",
            return_value=terminal,
        ),
        patch.object(
            cli_approval,
            "_current_utc_timestamp",
            return_value=timestamp,
        ),
        patch.object(
            challenge_persistence,
            "_transaction_utc_timestamp",
            return_value=timestamp,
        ),
    ):
        return approve_sequential_run_challenge_from_local_controlling_terminal(
            home=fixture.app_home,
        )


def _durable(fixture: _Fixture):
    challenge = read_durable_sequential_run_challenge(
        app_home=fixture.app_home,
        challenge_id=fixture.prepared.challenge.challenge_id,
    )
    if challenge is None:
        raise AssertionError("durable challenge disappeared.")
    return challenge


if __name__ == "__main__":
    unittest.main()
