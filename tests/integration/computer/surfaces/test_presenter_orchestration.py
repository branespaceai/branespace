from __future__ import annotations

import inspect
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
    approve_prepared_supervised_computer_execution_from_local_controlling_terminal,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerChallengePresenterDecisionReceipt,
    ComputerChallengePresenterDecisionResult,
    ComputerChallengePresenterDecisionState,
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    expire_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
)
from tests.support.computer.surfaces.presenter import (
    ACCESS_AT,
    APP_HOME,
    DECIDED_AT,
    EXPIRES_AT,
    TOKEN_BYTES,
    _decision_result,
    _fixture,
)
from tests.support.computer.surfaces.terminals import _FakeTerminal, _open_fake_terminal


class ComputerExecutionPresenterOrchestrationTests(unittest.TestCase):
    def test_public_boundary_requires_home_and_storage_provider(self) -> None:
        signature = inspect.signature(
            approve_supervised_computer_execution_from_local_controlling_terminal
        )

        self.assertEqual(tuple(signature.parameters), ("app_home", "storage_provider"))
        self.assertIs(
            signature.parameters["app_home"].kind,
            inspect.Parameter.KEYWORD_ONLY,
        )
        self.assertEqual(
            tuple(state.value for state in LocalComputerExecutionPresenterState),
            (
                "approved",
                "presenter_denied",
                "challenge_expired",
                "approval_denied",
                "unavailable",
                "outcome_unknown",
            ),
        )
        for forbidden in (
            "packet",
            "token",
            "phrase",
            "stream",
            "descriptor",
            "origin",
            "clock",
            "approved",
        ):
            self.assertNotIn(forbidden, str(signature).lower())

    def test_prepared_boundary_requires_storage_and_in_memory_packet(self) -> None:
        signature = inspect.signature(
            approve_prepared_supervised_computer_execution_from_local_controlling_terminal
        )

        self.assertEqual(
            tuple(signature.parameters), ("app_home", "storage_provider", "packet_payload")
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in signature.parameters.values()
            )
        )

    def test_prepared_packet_uses_same_persistence_flow_without_hidden_read(self) -> None:
        _, packet, _, prepared = _fixture(command_origin="local.cli")
        events: list[str] = []
        terminal = _FakeTerminal(packet_bytes=b"must-not-be-read", events=events)
        applied: dict[str, object] = {}

        def read_challenge(**kwargs: object) -> ComputerSupervisedChallenge:
            del kwargs
            events.append("immutable_read")
            return prepared

        def access_challenge(**kwargs: object) -> ComputerSupervisedChallenge:
            del kwargs
            events.append("access")
            return prepared

        def apply_decision(**kwargs: object) -> ComputerChallengePresenterDecisionResult:
            events.append("apply")
            applied["terminal_closed"] = terminal.closed
            return _decision_result(
                state=ComputerChallengePresenterDecisionState.APPROVED,
                expected=kwargs["expected"],
                presenter_approved=kwargs["presenter_approved"],
                transitioned_at=kwargs["transitioned_at"],
            )

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                side_effect=read_challenge,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=access_challenge,
            ),
            patch.object(
                presenter,
                "apply_presenter_decision",
                side_effect=apply_decision,
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, DECIDED_AT),
            ),
        ):
            state = approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
                packet_payload=packet.to_transport_payload(),
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.APPROVED)
        self.assertNotIn("terminal_read", events)
        self.assertEqual(
            events,
            [
                "terminal_open",
                "terminal_enter",
                "immutable_read",
                "access",
                "terminal_present_prepared",
                "terminal_exit",
                "apply",
            ],
        )
        self.assertEqual(applied, {"terminal_closed": True})

    def test_approval_command_policy_denial_precedes_terminal_and_durability(self) -> None:
        _, packet, _, _ = _fixture()
        denied_admission = Mock(return_value=False)
        with (
            patch.object(
                presenter,
                "admit_local_cli_supervised_computer_execution_approval",
                denied_admission,
            ),
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            pasted = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
            )
            prepared = (
                approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                    app_home=APP_HOME,
                    packet_payload=packet.to_transport_payload(),
                )
            )

        self.assertIs(pasted, LocalComputerExecutionPresenterState.APPROVAL_DENIED)
        self.assertIs(prepared, LocalComputerExecutionPresenterState.APPROVAL_DENIED)
        self.assertEqual(denied_admission.call_count, 2)
        open_terminal.assert_not_called()
        durable_read.assert_not_called()

    def test_exact_order_keeps_packet_hidden_until_access_reverification_and_closes_before_write(
        self,
    ) -> None:
        packet_bytes, _, _, prepared = _fixture()
        events: list[str] = []
        terminal = _FakeTerminal(packet_bytes=packet_bytes, events=events)
        real_parser = presenter.parse_unique_computer_execution_challenge_packet
        real_verifier = presenter.verify_computer_execution_challenge_packet
        applied: dict[str, object] = {}

        def parse_packet(payload: object):
            events.append("parse")
            return real_parser(payload)

        def read_challenge(*, app_home: Path, storage_provider: object, challenge_id: str):
            del app_home, storage_provider, challenge_id
            events.append("immutable_read")
            return prepared

        def verify_packet(*, parsed: object, challenge: ComputerSupervisedChallenge):
            events.append("verify")
            return real_verifier(parsed=parsed, challenge=challenge)

        def timestamp() -> str:
            events.append("clock")
            return ACCESS_AT if events.count("clock") == 1 else DECIDED_AT

        def access_challenge(
            *, app_home: Path, storage_provider: object, challenge_id: str, now: str
        ):
            del app_home, storage_provider, challenge_id
            self.assertEqual(now, ACCESS_AT)
            events.append("access")
            return prepared

        def apply_decision(
            *,
            app_home: Path,
            storage_provider: object,
            expected: ComputerSupervisedChallenge,
            presenter_approved: bool,
            transitioned_at: str,
        ):
            del app_home, storage_provider
            events.append("apply")
            applied.update(
                terminal_closed=terminal.closed,
                expected=expected,
                presenter_approved=presenter_approved,
                transitioned_at=transitioned_at,
            )
            return _decision_result(
                state=ComputerChallengePresenterDecisionState.APPROVED,
                expected=expected,
                presenter_approved=presenter_approved,
                transitioned_at=transitioned_at,
            )

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "parse_unique_computer_execution_challenge_packet",
                side_effect=parse_packet,
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                side_effect=read_challenge,
            ),
            patch.object(
                presenter,
                "verify_computer_execution_challenge_packet",
                side_effect=verify_packet,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=access_challenge,
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=timestamp,
            ),
            patch.object(
                presenter,
                "apply_presenter_decision",
                side_effect=apply_decision,
            ),
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.APPROVED)
        self.assertEqual(
            applied,
            {
                "terminal_closed": True,
                "expected": prepared,
                "presenter_approved": True,
                "transitioned_at": DECIDED_AT,
            },
        )
        self.assertEqual(
            events,
            [
                "terminal_open",
                "terminal_enter",
                "terminal_read",
                "parse",
                "immutable_read",
                "verify",
                "clock",
                "access",
                "verify",
                "terminal_present",
                "terminal_exit",
                "clock",
                "apply",
            ],
        )

    def test_presenter_is_origin_policy_free(self) -> None:
        for origin in ("local.cli", "local.http"):
            with self.subTest(origin=origin):
                packet_bytes, _, _, prepared = _fixture(command_origin=origin)
                terminal = _FakeTerminal(packet_bytes=packet_bytes)
                with (
                    patch.object(
                        presenter,
                        "open_local_computer_execution_controlling_terminal",
                        side_effect=_open_fake_terminal(terminal),
                    ),
                    patch.object(
                        presenter,
                        "read_durable_challenge",
                        return_value=prepared,
                    ),
                    patch.object(
                        presenter,
                        "access_durable_challenge",
                        return_value=prepared,
                    ),
                    patch.object(
                        presenter,
                        "_current_utc_timestamp",
                        side_effect=(ACCESS_AT, DECIDED_AT),
                    ),
                    patch.object(
                        presenter,
                        "apply_presenter_decision",
                        return_value=_decision_result(
                            state=ComputerChallengePresenterDecisionState.APPROVED,
                            expected=prepared,
                            presenter_approved=True,
                            transitioned_at=DECIDED_AT,
                        ),
                    ),
                ):
                    state = approve_supervised_computer_execution_from_local_controlling_terminal(
                        storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                        app_home=APP_HOME,
                    )

                self.assertIs(
                    state,
                    LocalComputerExecutionPresenterState.APPROVED,
                )

    def test_packet_mac_or_access_snapshot_drift_denies_before_display_or_decision(
        self,
    ) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        changed_packet = packet.to_transport_payload()
        changed_packet["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        cases = (
            (canonical_json_bytes(changed_packet), prepared, prepared),
            (
                packet_bytes,
                prepared,
                replace(
                    prepared,
                    binding_digest="sha256:" + ("5" * 64),
                ),
            ),
        )

        for presented_packet, immutable, accessed in cases:
            terminal = _FakeTerminal(packet_bytes=presented_packet)
            with (
                self.subTest(packet=presented_packet[:40]),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=immutable,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=accessed,
                ) as access,
                patch.object(presenter, "apply_presenter_decision") as apply,
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                    app_home=APP_HOME,
                )

            self.assertIs(
                state,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            )
            self.assertIsNone(terminal.display_bytes)
            apply.assert_not_called()
            if presented_packet != packet_bytes:
                access.assert_not_called()

    def test_access_expiry_and_nonprepared_state_never_display(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        expired = expire_computer_supervised_challenge(
            prepared,
            transitioned_at=EXPIRES_AT,
        )
        approved = approve_computer_supervised_challenge(
            prepared,
            transitioned_at=ACCESS_AT,
        )
        cases = (
            (expired, LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED),
            (approved, LocalComputerExecutionPresenterState.APPROVAL_DENIED),
        )
        for accessed, expected_state in cases:
            terminal = _FakeTerminal(packet_bytes=packet_bytes)
            with (
                self.subTest(state=accessed.state),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=accessed,
                ),
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
                patch.object(presenter, "apply_presenter_decision") as apply,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                    app_home=APP_HOME,
                )

            self.assertIs(state, expected_state)
            self.assertIsNone(terminal.display_bytes)
            apply.assert_not_called()

    def test_terminal_failures_never_apply_a_presenter_decision(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        cases = (
            (
                ComputerExecutionControllingTerminalInputError(),
                None,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                None,
                ComputerExecutionControllingTerminalInputError(),
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerExecutionControllingTerminalUnavailableError(),
                None,
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                None,
                ComputerExecutionControllingTerminalUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
        )
        for read_error, present_error, expected_state in cases:
            terminal = _FakeTerminal(
                packet_bytes=packet_bytes,
                read_error=read_error,
                present_error=present_error,
            )
            with (
                self.subTest(
                    read_error=type(read_error).__name__,
                    present_error=type(present_error).__name__,
                ),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
                patch.object(presenter, "apply_presenter_decision") as apply,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                    app_home=APP_HOME,
                )

            self.assertIs(state, expected_state)
            apply.assert_not_called()

    def test_terminal_open_failure_and_invalid_home_stop_before_packet_or_durability(
        self,
    ) -> None:
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=ComputerExecutionControllingTerminalUnavailableError(),
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
            )
        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        open_terminal.assert_called_once_with()
        durable_read.assert_not_called()

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=object(),
                app_home="not-a-path",  # type: ignore[arg-type]
            )
        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        open_terminal.assert_not_called()
        durable_read.assert_not_called()

    def test_terminal_cleanup_failure_overrides_an_early_unchanged_denial(self) -> None:
        terminal = _FakeTerminal(
            packet_bytes=b"not-json",
            close_error=ComputerExecutionControllingTerminalUnavailableError(),
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(presenter, "read_durable_challenge") as read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        read.assert_not_called()

    def test_terminal_cleanup_failure_cannot_downgrade_persistence_uncertainty(
        self,
    ) -> None:
        packet_bytes, _, _, prepared = _fixture()
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            close_error=ComputerExecutionControllingTerminalUnavailableError(),
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                return_value=prepared,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                return_value=ACCESS_AT,
            ),
            patch.object(presenter, "apply_presenter_decision") as apply,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                app_home=APP_HOME,
            )

        self.assertIs(
            state,
            LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
        )
        self.assertTrue(terminal.closed)
        apply.assert_not_called()

    def test_persistence_results_have_one_finite_non_sensitive_mapping(self) -> None:
        _, _, _, prepared = _fixture()
        cases = (
            (
                ComputerChallengePresenterDecisionState.APPROVED,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVED,
            ),
            (
                ComputerChallengePresenterDecisionState.PRESENTER_DENIED,
                False,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.EXPIRED,
                True,
                EXPIRES_AT,
                LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED,
            ),
            (
                ComputerChallengePresenterDecisionState.MISSING,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.NOT_PREPARED,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.CAS_LOST,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
        )
        for persisted, approved, transitioned_at, presented in cases:
            decision = _decision_result(
                state=persisted,
                expected=prepared,
                presenter_approved=approved,
                transitioned_at=transitioned_at,
            )
            with self.subTest(persisted=persisted):
                self.assertIs(
                    presenter._validated_presenter_state_from_persistence(
                        decision=decision,
                        expected=prepared,
                        presenter_approved=approved,
                        transitioned_at=transitioned_at,
                    ),
                    presented,
                )

        self.assertIs(
            presenter._validated_presenter_state_from_persistence(
                decision="approved",
                expected=prepared,
                presenter_approved=True,
                transitioned_at=DECIDED_AT,
            ),
            LocalComputerExecutionPresenterState.UNAVAILABLE,
        )
        rendered = repr(LocalComputerExecutionPresenterState.APPROVED)
        self.assertNotIn(
            ComputerExecutionChallengeToken(TOKEN_BYTES).to_transport_value(), rendered
        )
        self.assertNotIn("/bin/printf", rendered)

    def test_malformed_or_incoherent_persistence_capsules_never_report_a_transition(
        self,
    ) -> None:
        _, _, _, prepared = _fixture()
        valid = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )

        class ResultSubclass(ComputerChallengePresenterDecisionResult):
            pass

        subclass = ResultSubclass(
            state=valid.state,
            receipt=valid.receipt,
        )
        missing_receipt = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )
        object.__setattr__(missing_receipt, "receipt", None)
        corrupted_receipt = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )
        assert corrupted_receipt.receipt is not None
        object.__setattr__(
            corrupted_receipt.receipt.challenge,
            "fingerprint",
            "0" * 16,
        )

        other_prepared = replace(
            prepared,
            authority_scope=f"{prepared.authority_scope}:other",
        )
        other_approved = approve_computer_supervised_challenge(
            other_prepared,
            transitioned_at=DECIDED_AT,
        )
        wrong_expected_receipt = ComputerChallengePresenterDecisionResult(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            receipt=ComputerChallengePresenterDecisionReceipt(
                challenge=other_approved,
            ),
        )
        cases = (
            (object(), True),
            (subclass, True),
            (missing_receipt, True),
            (corrupted_receipt, True),
            (wrong_expected_receipt, True),
            (valid, False),
        )
        for decision, approved in cases:
            with self.subTest(decision_type=type(decision).__name__, approved=approved):
                self.assertIs(
                    presenter._validated_presenter_state_from_persistence(
                        decision=decision,
                        expected=prepared,
                        presenter_approved=approved,
                        transitioned_at=DECIDED_AT,
                    ),
                    LocalComputerExecutionPresenterState.UNAVAILABLE,
                )

    def test_persistence_failure_and_uncertainty_are_not_misreported(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        cases = (
            (
                "access_durable_challenge",
                ComputerExecutionPersistenceUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                "access_durable_challenge",
                ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
                LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
            ),
            (
                "apply_presenter_decision",
                ComputerExecutionPersistenceUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                "apply_presenter_decision",
                ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
                LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
            ),
        )
        for target, error, expected_state in cases:
            terminal = _FakeTerminal(packet_bytes=packet_bytes)
            patches = {
                "open_local_computer_execution_controlling_terminal": (
                    _open_fake_terminal(terminal)
                ),
                "read_durable_challenge": lambda **kwargs: prepared,
                "access_durable_challenge": lambda **kwargs: prepared,
                "apply_presenter_decision": lambda **kwargs: _decision_result(
                    state=ComputerChallengePresenterDecisionState.APPROVED,
                    expected=kwargs["expected"],
                    presenter_approved=kwargs["presenter_approved"],
                    transitioned_at=kwargs["transitioned_at"],
                ),
                "_current_utc_timestamp": lambda: ACCESS_AT,
            }
            patches[target] = Mock(side_effect=error)
            with self.subTest(target=target):
                with (
                    patch.object(
                        presenter,
                        "open_local_computer_execution_controlling_terminal",
                        side_effect=patches["open_local_computer_execution_controlling_terminal"],
                    ),
                    patch.object(
                        presenter,
                        "read_durable_challenge",
                        side_effect=patches["read_durable_challenge"],
                    ),
                    patch.object(
                        presenter,
                        "access_durable_challenge",
                        side_effect=patches["access_durable_challenge"],
                    ),
                    patch.object(
                        presenter,
                        "apply_presenter_decision",
                        side_effect=patches["apply_presenter_decision"],
                    ),
                    patch.object(
                        presenter,
                        "_current_utc_timestamp",
                        side_effect=patches["_current_utc_timestamp"],
                    ),
                ):
                    state = approve_supervised_computer_execution_from_local_controlling_terminal(
                        storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                        app_home=APP_HOME,
                    )
                self.assertIs(state, expected_state)


if __name__ == "__main__":
    unittest.main()
