from __future__ import annotations

import inspect
import pickle
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.bootstrap.home.paths import ensure_home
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
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionScope,
)
from tests.support.computer.persistence.execution import (
    APPROVED_AT,
    AUTHORITY_ID,
    AUTHORITY_SCOPE,
    CHALLENGE_ID,
    EXPIRES_AT,
    ISSUED_AT,
    OPERATION_ID,
    OTHER_CHALLENGE_ID,
    REQUEST_ARGUMENT_MARKER,
    REQUEST_CWD_MARKER,
    REQUEST_EXECUTABLE_MARKER,
    T1_AT,
    _commit_then_report_unknown,
    _http_idempotency,
    _prepared_challenge,
    _rollback_then_report_unknown,
)


class ComputerChallengePreparationAndApprovalPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_selected_core(self.app_home)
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

    def test_helpers_accept_only_metadata_challenge_and_one_decision_instant(self) -> None:
        prepare_signature = inspect.signature(persistence.prepare_durable_challenge)
        decision_signature = inspect.signature(persistence.apply_presenter_decision)
        self.assertEqual(
            tuple(prepare_signature.parameters),
            ("app_home", "storage_provider", "challenge", "now"),
        )
        self.assertEqual(
            tuple(decision_signature.parameters),
            ("app_home", "storage_provider", "expected", "presenter_approved", "transitioned_at"),
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in prepare_signature.parameters.values()
            )
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in decision_signature.parameters.values()
            )
        )
        introspection = (
            f"{prepare_signature!s}\n{decision_signature!s}\n"
            f"{persistence.ComputerChallengePreparationReceipt.__slots__!r}\n"
            f"{persistence.ComputerChallengePresenterDecisionReceipt.__slots__!r}\n"
            f"{persistence.ComputerChallengePreparationPersistenceResult.__slots__!r}\n"
            f"{persistence.ComputerChallengePresenterDecisionResult.__slots__!r}"
        ).lower()
        for forbidden in ("token", "packet", "phrase", "plan", "request", "catalog"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, introspection)

    def test_prepare_commits_once_freshly_confirms_and_exposes_no_content(self) -> None:
        opened_connections: list[sqlite3.Connection] = []
        original_session = SQLiteConversationStorageProvider.session

        @contextmanager
        def tracked_session(provider, **options):
            with original_session(provider, **options) as session:
                opened_connections.append(session._connection)
                yield session

        with patch.object(
            SQLiteConversationStorageProvider,
            "session",
            tracked_session,
        ):
            result = self._prepare()
        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge, self.prepared)
        self.assertEqual(len(opened_connections), 2)
        self.assertIsNot(opened_connections[0], opened_connections[1])
        for connection in opened_connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.assertNotIn(CHALLENGE_ID, repr(result))
        self.assertNotIn(CHALLENGE_ID, repr(result.receipt))
        with self.assertRaises(TypeError):
            pickle.dumps(result)
        with self.assertRaises(TypeError):
            pickle.dumps(result.receipt)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            row = connection.execute(
                "SELECT * FROM computer_supervised_challenges WHERE challenge_id = ?",
                (CHALLENGE_ID,),
            ).fetchone()
            self.assertIsNotNone(row)
            durable_text = "\n".join(str(value) for value in row if value is not None)
        for forbidden in (
            REQUEST_EXECUTABLE_MARKER,
            REQUEST_ARGUMENT_MARKER,
            REQUEST_CWD_MARKER,
            "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, durable_text)

    def test_only_prepared_outcome_can_carry_a_preparation_receipt(self) -> None:
        prepared_result = self._prepare()
        self.assertIsNotNone(prepared_result.receipt)
        assert prepared_result.receipt is not None
        for state in (
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
            ComputerChallengePreparationState.APPROVED_EXISTS,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        ):
            with (
                self.subTest(state=state),
                self.assertRaises(TypeError),
            ):
                persistence.ComputerChallengePreparationPersistenceResult(
                    state=state,
                    receipt=prepared_result.receipt,
                )

    def test_prepare_reports_approved_exists_without_a_receipt(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        approved = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        self.assertIs(
            approved.state,
            persistence.ComputerChallengePresenterDecisionState.APPROVED,
        )
        other, _, _, _ = _prepared_challenge(challenge_id=OTHER_CHALLENGE_ID)
        result = self._prepare(other, now=APPROVED_AT)
        self.assertIs(result.state, ComputerChallengePreparationState.APPROVED_EXISTS)
        self.assertIsNone(result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            approved.receipt.challenge if approved.receipt is not None else None,
        )
        self.assertIsNone(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=OTHER_CHALLENGE_ID,
            )
        )

    def test_prepare_reports_durable_resource_quarantine_without_a_receipt(
        self,
    ) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        approved = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        assert approved.receipt is not None
        t1 = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            approved_challenge=approved.receipt.challenge,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=_http_idempotency(approved.receipt.challenge),
        )
        self.assertIs(t1.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        other, _, _, _ = _prepared_challenge(challenge_id=OTHER_CHALLENGE_ID)
        result = self._prepare(other, now=T1_AT)
        self.assertIs(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.receipt)
        self.assertIsNone(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=OTHER_CHALLENGE_ID,
            )
        )

    def test_prepare_maps_active_limit_without_a_receipt(self) -> None:
        with patch.object(
            SQLiteComputerExecutionStore,
            "prepare_challenge",
            autospec=True,
            return_value=ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
                challenge=None,
            ),
        ) as preparation_fault:
            result = self._prepare()
        preparation_fault.assert_called_once()
        self.assertIs(
            result.state,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        )
        self.assertIsNone(result.receipt)

    def test_prepare_commit_acknowledgement_loss_releases_no_receipt(self) -> None:
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            self._prepare()
        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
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
        self.assertIsNone(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            )
        )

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
        self.assertIsNone(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            )
        )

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
            persisted = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(CHALLENGE_ID)
        self.assertEqual(persisted, self.prepared)

    def test_prepare_denials_reject_an_unexpected_durable_candidate(self) -> None:
        real_prepare = SQLiteComputerExecutionStore.prepare_challenge

        def misreporting_prepare(
            reported_state: ComputerChallengePreparationState,
        ) -> object:
            def persist_then_misreport(
                store: SQLiteComputerExecutionStore,
                *,
                scope: TransactionScope,
                challenge: ComputerSupervisedChallenge,
                now: str,
            ) -> ComputerChallengePreparationResult:
                persisted = real_prepare(
                    store,
                    scope=scope,
                    challenge=challenge,
                    now=now,
                )
                if persisted.state is not ComputerChallengePreparationState.PREPARED:
                    raise AssertionError("fault precondition did not persist a challenge")
                return ComputerChallengePreparationResult(
                    state=reported_state,
                    challenge=None,
                )

            return persist_then_misreport

        for index, state in enumerate(
            (
                ComputerChallengePreparationState.RESOURCE_QUARANTINED,
                ComputerChallengePreparationState.APPROVED_EXISTS,
                ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
            ),
            start=1,
        ):
            with self.subTest(state=state):
                home = ensure_home(Path(self._tmpdir.name) / f".branespace-denial-fault-{index}")
                initialize_selected_core(home)
                candidate, _, _, _ = _prepared_challenge()

                with (
                    patch.object(
                        SQLiteComputerExecutionStore,
                        "prepare_challenge",
                        new=misreporting_prepare(state),
                    ),
                    self.assertRaises(
                        persistence.ComputerExecutionPersistenceOutcomeUnknownError
                    ) as captured,
                ):
                    persistence.prepare_durable_challenge(
                        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                        app_home=home,
                        challenge=candidate,
                        now=ISSUED_AT,
                    )

                self.assertIsNone(captured.exception.quarantine_hint)
                self.assertEqual(
                    persistence.read_durable_challenge(
                        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                        app_home=home,
                        challenge_id=CHALLENGE_ID,
                    ),
                    candidate,
                )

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
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_approval_accesses_first_then_uses_one_cas(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        events: list[str] = []
        real_access = SQLiteComputerExecutionStore.access_challenge
        real_cas = SQLiteComputerExecutionStore.compare_and_set_challenge

        def tracked_access(
            store: SQLiteComputerExecutionStore,
            *,
            scope: TransactionScope,
            challenge_id: str,
            now: str,
        ) -> ComputerSupervisedChallenge | None:
            events.append("access")
            return real_access(
                store,
                scope=scope,
                challenge_id=challenge_id,
                now=now,
            )

        def tracked_cas(
            store: SQLiteComputerExecutionStore,
            *,
            scope: TransactionScope,
            expected: ComputerSupervisedChallenge,
            replacement: ComputerSupervisedChallenge,
        ) -> ComputerSupervisedChallenge:
            events.append("cas")
            return real_cas(
                store,
                scope=scope,
                expected=expected,
                replacement=replacement,
            )

        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "access_challenge",
                new=tracked_access,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "compare_and_set_challenge",
                new=tracked_cas,
            ),
        ):
            result = persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=prepared_result.receipt.challenge,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        self.assertEqual(events, ["access", "cas"])
        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.APPROVED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge.state.value, "approved")
        self.assertEqual(result.receipt.challenge.approved_at, APPROVED_AT)
        self.assertNotIn(CHALLENGE_ID, repr(result))
        self.assertNotIn(CHALLENGE_ID, repr(result.receipt))
        with self.assertRaises(TypeError):
            pickle.dumps(result)
        with self.assertRaises(TypeError):
            pickle.dumps(result.receipt)

    def test_presenter_denial_is_one_irreversible_metadata_only_transition(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None

        result = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=False,
            transitioned_at=APPROVED_AT,
        )

        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.PRESENTER_DENIED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        denied = result.receipt.challenge
        self.assertEqual(denied.state.value, "invalidated")
        self.assertIs(
            denied.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )
        repeated = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=T1_AT,
        )
        self.assertIs(
            repeated.state,
            persistence.ComputerChallengePresenterDecisionState.NOT_PREPARED,
        )
        self.assertIsNone(repeated.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            denied,
        )

    def test_presenter_decision_expires_before_deciding(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None

        result = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=EXPIRES_AT,
        )

        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.EXPIRED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge.state.value, "expired")
        self.assertIs(
            result.receipt.challenge.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )

    def test_presenter_decision_separates_missing_and_stale_expected(self) -> None:
        missing = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=self.prepared,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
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
        stale_result = persistence.apply_presenter_decision(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=stale,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        self.assertIs(
            stale_result.state,
            persistence.ComputerChallengePresenterDecisionState.CAS_LOST,
        )
        self.assertIsNone(stale_result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_reports_injected_cas_loss_after_proven_rollback(
        self,
    ) -> None:
        self._prepare()
        with patch.object(
            SQLiteComputerExecutionStore,
            "compare_and_set_challenge",
            autospec=True,
            side_effect=ComputerExecutionCompareAndSetError("injected compare-and-set loss"),
        ) as cas_fault:
            result = persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        cas_fault.assert_called_once()
        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.CAS_LOST,
        )
        self.assertIsNone(result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_commit_acknowledgement_loss_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        persisted = persistence.read_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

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
            persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=False,
                transitioned_at=APPROVED_AT,
            )

        cas_fault.assert_called_once()
        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_fresh_readback_mismatch_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                persistence,
                "read_durable_challenge",
                autospec=True,
                return_value=self.prepared,
            ) as readback_fault,
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        readback_fault.assert_called_once()
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            persisted = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(CHALLENGE_ID)
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

    def test_concurrent_presenter_decisions_apply_at_most_once(self) -> None:
        self._prepare()

        def decide(_: int) -> persistence.ComputerChallengePresenterDecisionResult:
            return persistence.apply_presenter_decision(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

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
        persisted = persistence.read_durable_challenge(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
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
                persistence.apply_presenter_decision(
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(self.app_home)
                    ),
                    app_home=self.app_home,
                    expected=self.prepared,
                    presenter_approved=value,  # type: ignore[arg-type]
                    transitioned_at=APPROVED_AT,
                )

        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )


if __name__ == "__main__":
    unittest.main()
