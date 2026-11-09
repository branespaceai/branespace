from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
    approve_prepared_supervised_computer_execution_from_local_controlling_terminal,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.app.services.computer_executions.persistence.operations import (
    prepare_durable_challenge,
    read_durable_challenge,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from tests.support.computer.surfaces.presenter import (
    ACCESS_AT,
    CHALLENGE_ID,
    DECIDED_AT,
    EXPIRES_AT,
    ISSUED_AT,
    _fixture,
)
from tests.support.computer.surfaces.terminals import _FakeTerminal, _open_fake_terminal


class ComputerExecutionPresenterPersistenceIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_selected_core(self.app_home)

    def _assert_durable_transition(
        self,
        *,
        approved: bool,
        expected_result: LocalComputerExecutionPresenterState,
        expected_challenge_state: str,
        expected_invalidation: ComputerSupervisedChallengeInvalidationCode | None,
        prepared_in_memory: bool = False,
    ) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        persisted = prepare_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        self.assertIsNotNone(persisted.receipt)
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            presenter_approved=approved,
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, DECIDED_AT),
            ),
        ):
            if prepared_in_memory:
                result = (
                    approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                        storage_provider=SQLiteConversationStorageProvider(
                            database_path(self.app_home)
                        ),
                        app_home=self.app_home,
                        packet_payload=packet.to_transport_payload(),
                    )
                )
            else:
                result = approve_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(self.app_home)
                    ),
                    app_home=self.app_home,
                )

        self.assertIs(result, expected_result)
        durable = read_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(durable)
        assert durable is not None
        self.assertEqual(durable.state.value, expected_challenge_state)
        self.assertIs(durable.invalidation_code, expected_invalidation)
        self.assertTrue(terminal.closed)

    def test_correct_complete_phrase_durably_approves(self) -> None:
        self._assert_durable_transition(
            approved=True,
            expected_result=LocalComputerExecutionPresenterState.APPROVED,
            expected_challenge_state="approved",
            expected_invalidation=None,
        )

    def test_wrong_complete_phrase_durably_denies(self) -> None:
        self._assert_durable_transition(
            approved=False,
            expected_result=LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            expected_challenge_state="invalidated",
            expected_invalidation=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
        )

    def test_in_memory_prepared_packet_uses_identical_durable_decision(self) -> None:
        self._assert_durable_transition(
            approved=False,
            expected_result=LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            expected_challenge_state="invalidated",
            expected_invalidation=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
            prepared_in_memory=True,
        )

    def test_challenge_expiring_during_human_review_cannot_be_approved(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        prepare_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            presenter_approved=True,
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, EXPIRES_AT),
            ),
        ):
            result = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
            )

        self.assertIs(
            result,
            LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED,
        )
        durable = read_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(durable)
        assert durable is not None
        self.assertEqual(durable.state.value, "expired")
        self.assertIs(
            durable.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )

    def test_mac_bad_packet_leaves_real_prepared_row_unchanged(self) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        prepare_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        payload = packet.to_transport_payload()
        payload["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        terminal = _FakeTerminal(packet_bytes=canonical_json_bytes(payload))

        with patch.object(
            presenter,
            "open_local_computer_execution_controlling_terminal",
            side_effect=_open_fake_terminal(terminal),
        ):
            result = approve_supervised_computer_execution_from_local_controlling_terminal(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
            )

        self.assertIs(
            result,
            LocalComputerExecutionPresenterState.APPROVAL_DENIED,
        )
        self.assertEqual(
            read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            prepared,
        )
        self.assertIsNone(terminal.display_bytes)


if __name__ == "__main__":
    unittest.main()
