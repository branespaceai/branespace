from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionCompareAndSetError,
)
from tests.support.computer.persistence.execution import (
    APPROVED_AT,
    AUTHORITY_SCOPE,
    CHALLENGE_ID,
    ISSUED_AT,
    _prepared_challenge,
    _rollback_then_report_unknown,
    _store,
)
from tests.support.substrate.home import initialized_home


def _read_challenge(home: Path, challenge_id: str) -> ComputerSupervisedChallenge | None:
    return persistence.read_durable_challenge(
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
        app_home=home,
        challenge_id=challenge_id,
    )


class ComputerChallengePreparationAndApprovalPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app_home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        (
            self.prepared,
            self.limits,
            self.policy,
            self.binding,
        ) = _prepared_challenge()

    def _prepare(
        self,
        challenge: ComputerSupervisedChallenge | None = None,
        *,
        now: str = ISSUED_AT,
    ) -> persistence.ComputerChallengePreparationPersistenceResult:
        return persistence.prepare_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge=self.prepared if challenge is None else challenge,
            now=now,
        )

    def _decide(
        self,
        expected: ComputerSupervisedChallenge,
        *,
        presenter_approved: bool,
        transitioned_at: str = APPROVED_AT,
    ) -> persistence.ComputerChallengePresenterDecisionResult:
        return persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=expected,
            presenter_approved=presenter_approved,
            transitioned_at=transitioned_at,
        )

    def test_prepare_rollback_uncertainty_is_outcome_unknown(self) -> None:
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "prepare_challenge",
                autospec=True,
                side_effect=RuntimeError("injected preparation failure"),
            ) as preparation_fault,
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            self._prepare()
        preparation_fault.assert_called_once()
        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertIsNone(_read_challenge(self.app_home, CHALLENGE_ID))

    def test_prepare_proven_rollback_is_unavailable(self) -> None:
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "prepare_challenge",
                autospec=True,
                side_effect=RuntimeError("injected preparation failure"),
            ) as preparation_fault,
            self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError) as captured,
        ):
            self._prepare()
        preparation_fault.assert_called_once()
        self.assertEqual(
            str(captured.exception),
            persistence.PERSISTENCE_UNAVAILABLE_REASON,
        )
        self.assertNotIn("injected", repr(captured.exception))
        self.assertIsNone(_read_challenge(self.app_home, CHALLENGE_ID))

    def test_prepare_fresh_readback_mismatch_is_outcome_unknown(self) -> None:
        with (
            patch.object(
                persistence,
                "read_durable_challenge",
                autospec=True,
                return_value=None,
            ) as readback_fault,
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            self._prepare()

        readback_fault.assert_called_once()
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            persisted = _store(connection).get_challenge(CHALLENGE_ID)
        self.assertEqual(persisted, self.prepared)

    def test_prepare_post_commit_close_failure_is_outcome_unknown(self) -> None:
        original_session = SQLiteConversationStorageProvider.session
        close_failure_injected = False

        @contextmanager
        def close_failing_session(provider, **options):
            nonlocal close_failure_injected
            with original_session(provider, **options) as session:
                yield session
            close_failure_injected = True
            raise RuntimeError("injected session close failure")

        with (
            patch.object(
                SQLiteConversationStorageProvider,
                "session",
                close_failing_session,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            self._prepare()

        self.assertTrue(close_failure_injected)
        self.assertEqual(
            _read_challenge(self.app_home, CHALLENGE_ID),
            self.prepared,
        )

    def test_presenter_decision_separates_missing_and_stale_expected(self) -> None:
        missing = self._decide(self.prepared, presenter_approved=True)
        self.assertIs(
            missing.state,
            persistence.ComputerChallengePresenterDecisionState.MISSING,
        )
        self.assertIsNone(missing.receipt)

        self._prepare()
        stale, _, _, _ = _prepared_challenge(
            challenge_id=CHALLENGE_ID,
            authority_scope=f"{AUTHORITY_SCOPE}:stale",
        )
        stale_result = self._decide(stale, presenter_approved=True)
        self.assertIs(
            stale_result.state,
            persistence.ComputerChallengePresenterDecisionState.CAS_LOST,
        )
        self.assertIsNone(stale_result.receipt)
        self.assertEqual(
            _read_challenge(self.app_home, CHALLENGE_ID),
            self.prepared,
        )

    def test_presenter_decision_rollback_uncertainty_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "compare_and_set_challenge",
                autospec=True,
                side_effect=ComputerExecutionCompareAndSetError("injected compare-and-set loss"),
            ) as cas_fault,
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            self._decide(self.prepared, presenter_approved=False)

        cas_fault.assert_called_once()
        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertEqual(
            _read_challenge(self.app_home, CHALLENGE_ID),
            self.prepared,
        )

    def test_concurrent_presenter_decisions_apply_at_most_once(self) -> None:
        self._prepare()

        def decide(_: int) -> persistence.ComputerChallengePresenterDecisionResult:
            return self._decide(self.prepared, presenter_approved=True)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(executor.map(decide, range(2)))

        self.assertCountEqual(
            (result.state for result in results),
            (
                persistence.ComputerChallengePresenterDecisionState.APPROVED,
                persistence.ComputerChallengePresenterDecisionState.NOT_PREPARED,
            ),
        )
        self.assertEqual(
            sum(result.receipt is not None for result in results),
            1,
        )
        persisted = _read_challenge(self.app_home, CHALLENGE_ID)
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

    def test_presenter_decision_requires_an_exact_boolean_without_mutation(self) -> None:
        self._prepare()

        for value in (1, 0, "yes", None):
            with (
                self.subTest(value=value),
                self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError),
            ):
                self._decide(
                    self.prepared,
                    presenter_approved=value,  # type: ignore[arg-type]
                )

        self.assertEqual(
            _read_challenge(self.app_home, CHALLENGE_ID),
            self.prepared,
        )


if __name__ == "__main__":
    unittest.main()
