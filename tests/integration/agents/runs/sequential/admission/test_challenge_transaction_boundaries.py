from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as persistence,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
    sequential_run_cli_approval_phrase,
)
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _AFTER_APPROVAL,
    _EXPIRES,
    _ISSUED,
    _prepared_fixture,
)
from tests.support.computer.persistence.execution import _CloseFailingConnection


class SequentialAgentChallengeTransactionBoundaryTests(unittest.TestCase):
    def test_prepare_crossing_expiry_under_write_lock_rolls_back_without_row(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _prepared_fixture(Path(temporary))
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
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _prepared_fixture(Path(temporary))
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
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _prepared_fixture(Path(temporary))
            challenge = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert challenge is not None and custody is not None
            attempted_begin = Event()
            provider = select_core_storage(fixture.app_home).conversation_storage()
            real_connect = manager.connect_existing_database

            def observed_connect(path: Path) -> _BeginObservedConnection:
                return _BeginObservedConnection(real_connect(path), attempted_begin)

            def expired_after_lock(session, scope) -> str:
                session.require_participants(scope)
                return _EXPIRES

            with closing(real_connect(database_path(fixture.app_home))) as blocker:
                blocker.execute("BEGIN IMMEDIATE")
                try:
                    with (
                        patch.object(
                            manager,
                            "connect_existing_database",
                            side_effect=observed_connect,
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
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _prepared_fixture(Path(temporary))
            challenge = fixture.prepared.challenge
            custody = fixture.prepared.token_custody
            assert challenge is not None and custody is not None
            provider = select_core_storage(fixture.app_home).conversation_storage()
            real_connect = manager.connect_existing_database

            def close_failing_connect(path: Path) -> _CloseFailingConnection:
                return _CloseFailingConnection(real_connect(path))

            with (
                patch.object(
                    manager,
                    "connect_existing_database",
                    side_effect=close_failing_connect,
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

            durable = persistence.read_durable_sequential_run_challenge(
                app_home=fixture.app_home,
                storage_provider=provider,
                challenge_id=challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)

    def test_approval_strict_readback_failure_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _prepared_fixture(Path(temporary))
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


class _BeginObservedConnection:
    def __init__(self, connection: sqlite3.Connection, attempted_begin: Event) -> None:
        self._connection = connection
        self._attempted_begin = attempted_begin

    def execute(self, statement: str, *args: object):
        if statement == "BEGIN IMMEDIATE":
            self._attempted_begin.set()
        return self._connection.execute(statement, *args)

    def __getattr__(self, name: str):
        return getattr(self._connection, name)

    def close(self) -> None:
        self._connection.close()


def _delete_challenge(app_home: Path, challenge_id: str) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute(
            "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
            (challenge_id,),
        )
        connection.commit()


if __name__ == "__main__":
    unittest.main()
