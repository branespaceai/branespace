from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as persistence,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _AFTER_APPROVAL,
    _EXPIRES,
    _ISSUED,
    _prepared_fixture,
)


class SequentialAgentChallengeTransactionBoundaryTests(unittest.TestCase):
    def test_prepare_crossing_expiry_under_write_lock_rolls_back_without_row(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            assert challenge is not None
            _delete_challenge(fixture.app_home, challenge.challenge_id)

            observed_in_transaction: list[bool] = []

            def expired_after_lock(session, scope) -> str:
                session.require_participants(scope)
                observed_in_transaction.append(True)
                return _EXPIRES

            with (
                patch.object(
                    persistence,
                    "_transaction_utc_timestamp",
                    side_effect=expired_after_lock,
                ),
                self.assertRaises(
                    persistence.SequentialRunInitialChallengePersistenceUnavailableError
                ),
            ):
                persistence.prepare_durable_sequential_run_challenge(
                    app_home=fixture.app_home,
                    challenge=challenge,
                    now=_ISSUED,
                )

            self.assertEqual(observed_in_transaction, [True])
            self.assertIsNone(
                persistence.read_durable_sequential_run_challenge(
                    app_home=fixture.app_home,
                    challenge_id=challenge.challenge_id,
                )
            )

    def test_access_crossing_expiry_uses_transaction_time_and_commits_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            assert challenge is not None
            observed_in_transaction: list[bool] = []

            def expired_after_lock(session, scope) -> str:
                session.require_participants(scope)
                observed_in_transaction.append(True)
                return _EXPIRES

            with patch.object(
                persistence,
                "_transaction_utc_timestamp",
                side_effect=expired_after_lock,
            ):
                accessed = persistence.access_durable_sequential_run_challenge(
                    app_home=fixture.app_home,
                    challenge_id=challenge.challenge_id,
                    now=_AFTER_APPROVAL,
                )

            assert accessed is not None
            self.assertEqual(observed_in_transaction, [True])
            self.assertIs(accessed.state, SequentialRunSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                persistence.read_durable_sequential_run_challenge(
                    app_home=fixture.app_home,
                    challenge_id=challenge.challenge_id,
                ),
                accessed,
            )

    def test_approval_waiting_for_write_lock_cannot_use_stale_prelock_time(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert challenge is not None and custody is not None
            attempted_begin = Event()
            selected = resources.enter_context(select_core_storage(fixture.app_home))
            provider = selected.conversation_storage()
            with provider.session() as warmed, warmed.transaction():
                native = warmed._connection.native_for_validation()
            execute = SQLiteUnitOfWork._execute_owned_transaction

            def observed_begin(transactions, statement):
                if statement == "BEGIN IMMEDIATE":
                    self.assertIs(transactions._connection.native_for_validation(), native)
                    attempted_begin.set()
                return execute(transactions, statement)

            def expired_after_lock(session, scope) -> str:
                session.require_participants(scope)
                return _EXPIRES

            with closing(connect_existing_database(database_path(fixture.app_home))) as blocker:
                blocker.execute("BEGIN IMMEDIATE")
                try:
                    with (
                        patch.object(
                            SQLiteUnitOfWork,
                            "_execute_owned_transaction",
                            observed_begin,
                        ),
                        patch.object(
                            persistence,
                            "_transaction_utc_timestamp",
                            side_effect=expired_after_lock,
                        ),
                        ThreadPoolExecutor(max_workers=1) as executor,
                    ):
                        future = executor.submit(
                            persistence.apply_cli_sequential_run_challenge_decision,
                            app_home=fixture.app_home,
                            storage_provider=provider,
                            expected=challenge,
                            prepare_result=custody.prepare_result,
                            approval_phrase=sequential_run_cli_approval_phrase(
                                custody.prepare_result.plan_commitment
                            ),
                            transitioned_at=_AFTER_APPROVAL,
                        )
                        self.assertTrue(attempted_begin.wait(timeout=2.0))
                        self.assertFalse(future.done())
                        blocker.execute("COMMIT")
                        result = future.result(timeout=5.0)
                finally:
                    if blocker.in_transaction:
                        blocker.execute("ROLLBACK")

            self.assertIs(result.state, SequentialRunSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                persistence.read_durable_sequential_run_challenge(
                    app_home=fixture.app_home,
                    storage_provider=provider,
                    challenge_id=challenge.challenge_id,
                ),
                result,
            )

    def test_approval_postcommit_close_failure_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert challenge is not None and custody is not None
            selected = select_core_storage(fixture.app_home)
            provider = selected.conversation_storage()
            owner = provider.connection_owner._owner
            closed = []

            def close_selection():
                if closed:
                    with self.assertRaises(CoreStorageUnavailable):
                        selected.close()
                else:
                    selected.close()

            resources.callback(close_selection)
            # Exercise cleanup of the actual retained physical object, not a
            # constructor that a warmed selected owner can legitimately skip.
            with provider.session() as warmed, warmed.transaction():
                native = warmed._connection.native_for_validation()
            returning = owner._return

            def fail_close_after_commit(lease, *, body_failed):
                if not lease._transport.profile.readonly and not body_failed:
                    self.assertIs(lease.connection, native)
                    self.assertFalse(native.in_transaction)
                    lease.discard()
                    lease._transport.manager = _CloseFailureAfterExit(
                        lease._transport.manager, closed
                    )
                returning(lease, body_failed=body_failed)

            with (
                patch.object(
                    owner,
                    "_return",
                    fail_close_after_commit,
                ),
                patch.object(
                    persistence,
                    "_transaction_utc_timestamp",
                    return_value=_AFTER_APPROVAL,
                ),
                self.assertRaises(
                    persistence.SequentialRunInitialChallengePersistenceOutcomeUnknownError
                ),
            ):
                persistence.apply_cli_sequential_run_challenge_decision(
                    app_home=fixture.app_home,
                    storage_provider=provider,
                    expected=challenge,
                    prepare_result=custody.prepare_result,
                    approval_phrase=sequential_run_cli_approval_phrase(
                        custody.prepare_result.plan_commitment
                    ),
                    transitioned_at=_AFTER_APPROVAL,
                )

            self.assertEqual(closed, [True])
            self.assertEqual(owner.state().active, 0)
            self.assertEqual(owner.state().cleanup_failures, 1)
            self.assertEqual(owner.state().failed_closures, 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                native.execute("SELECT 1")
            # The faulted owner stays fenced; a separately owned observer can
            # establish what durably happened without replaying the decision.
            observer = resources.enter_context(select_core_storage(fixture.app_home))
            durable = persistence.read_durable_sequential_run_challenge(
                app_home=fixture.app_home,
                storage_provider=observer.conversation_storage(),
                challenge_id=challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)

    def test_approval_strict_readback_failure_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert challenge is not None and custody is not None

            with (
                patch.object(
                    persistence,
                    "_transaction_utc_timestamp",
                    return_value=_AFTER_APPROVAL,
                ),
                patch.object(
                    persistence,
                    "read_durable_sequential_run_challenge",
                    side_effect=(
                        persistence.SequentialRunInitialChallengePersistenceUnavailableError
                    ),
                ),
                self.assertRaises(
                    persistence.SequentialRunInitialChallengePersistenceOutcomeUnknownError
                ),
            ):
                persistence.apply_cli_sequential_run_challenge_decision(
                    app_home=fixture.app_home,
                    expected=challenge,
                    prepare_result=custody.prepare_result,
                    approval_phrase=sequential_run_cli_approval_phrase(
                        custody.prepare_result.plan_commitment
                    ),
                    transitioned_at=_AFTER_APPROVAL,
                )

            durable = persistence.read_durable_sequential_run_challenge(
                app_home=fixture.app_home,
                challenge_id=challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)


class _CloseFailureAfterExit:
    def __init__(self, manager, closed):
        self.manager, self.closed = manager, closed

    def __exit__(self, *arguments):
        self.manager.__exit__(*arguments)
        self.closed.append(True)
        raise RuntimeError("injected lost native close acknowledgement")


def _delete_challenge(app_home: Path, challenge_id: str) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute(
            "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
            (challenge_id,),
        )
        connection.commit()


if __name__ == "__main__":
    unittest.main()
