from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from tests.support.computer.persistence.execution import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    EXPIRES_AT,
    OPERATION_ID,
    OTHER_AUTHORITY_ID,
    OTHER_OPERATION_ID,
    T1_AT,
    _ApprovedExecutionMixin,
    _http_idempotency,
    _row_count,
    _store,
)
from tests.support.substrate.home import initialized_home


def _fail_session_close():
    original_session = SQLiteConversationStorageProvider.session

    @contextmanager
    def close_failing_session(provider, **options):
        with original_session(provider, **options) as session:
            yield session
        raise RuntimeError("injected session close failure")

    return patch.object(SQLiteConversationStorageProvider, "session", close_failing_session)


class ComputerExecutionPersistenceServiceTests(_ApprovedExecutionMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.app_home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        with self._connection() as connection:
            self.startup_events = SQLiteEventStore(connection).list_events()
        self._arrange_approval()

    def _inspection(self, connection: sqlite3.Connection):
        inspection = _store(connection).inspect_operation(OPERATION_ID)
        self.assertIsNotNone(inspection)
        assert inspection is not None
        return inspection

    def test_http_idempotency_capsule_snapshots_and_validates_inputs(self) -> None:
        scope = self.idempotency.scope

        def capsule(*, now: str, expires_at: str):
            return persistence.ComputerExecutionHttpIdempotency(
                scope=scope,
                idempotency_key=self.idempotency.idempotency_key,
                request_digest=self.idempotency.request_digest,
                now=now,
                expires_at=expires_at,
            )

        snapshot = capsule(now=self.idempotency.now, expires_at=self.idempotency.expires_at)
        self.assertEqual(snapshot.scope, scope)
        self.assertIsNot(snapshot.scope, scope)
        with self.assertRaises(ValueError):
            capsule(now="2026-07-22T12:00:02.000Z", expires_at=self.idempotency.expires_at)
        with self.assertRaises(ValueError):
            capsule(now=self.idempotency.now, expires_at=self.idempotency.now)

    def test_t1_expiry_rolls_back_idempotency_then_persists_only_expiry(self) -> None:
        idempotency = _http_idempotency(
            self.approved,
            now=EXPIRES_AT,
            expires_at="2026-07-23T12:05:00Z",
        )

        result = self._persist_t1(idempotency, recorded_at=EXPIRES_AT)

        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.EXPIRED)
        self.assertIsNone(result.receipt)
        self.assertIsNone(result.idempotency_record)
        with self._connection() as connection:
            store = _store(connection)
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_duplicate_race_with_missing_operation_fails_closed(self) -> None:
        with self._connection() as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = SQLiteCommandIdempotencyRegistry(connection)
            with transactions.transaction():
                registry.reserve(
                    scope=self.idempotency.scope,
                    idempotency_key=self.idempotency.idempotency_key,
                    request_digest=self.idempotency.request_digest,
                    selected_provider_id=None,
                    invocation_id=OPERATION_ID,
                    now=self.idempotency.now,
                    expires_at=self.idempotency.expires_at,
                )

        with self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError):
            self._persist_t1(self.idempotency)

        with self._connection() as connection:
            store = _store(connection)
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 1)

    def test_duplicate_t1_rolls_back_without_overwriting_first_admission(self) -> None:
        first = self._persist_and_confirm_t1()
        with self._connection() as connection:
            counts_before = {
                table: _row_count(connection, table)
                for table in (
                    "events",
                    "computer_supervised_authorities",
                    "computer_execution_operations",
                    "command_idempotency",
                )
            }

        duplicate = self._persist_t1(
            self.idempotency,
            authority_id=OTHER_AUTHORITY_ID,
            operation_id=OTHER_OPERATION_ID,
        )

        self.assertIs(
            duplicate.state,
            persistence.ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
        )
        self.assertIsNone(duplicate.receipt)
        self.assertEqual(
            duplicate.idempotency_record,
            first.receipt.idempotency_reservation,
        )
        with self._connection() as connection:
            counts_after = {table: _row_count(connection, table) for table in counts_before}
            store = _store(connection)
            self.assertEqual(
                store.get_challenge(CHALLENGE_ID),
                first.receipt.challenge,
            )
            self.assertIsNone(store.get_authority(OTHER_AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OTHER_OPERATION_ID))
        self.assertEqual(counts_after, counts_before)

    def test_access_post_commit_close_failure_is_unknown_after_expiry(self) -> None:
        with (
            _fail_session_close(),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError) as error,
        ):
            persistence.access_durable_challenge(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
                now=EXPIRES_AT,
            )

        self.assertIsNone(error.exception.quarantine_hint)
        with self._connection() as connection:
            store = _store(connection)
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")

    def test_invalidation_post_commit_close_failure_is_unknown_after_write(self) -> None:
        with (
            _fail_session_close(),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError) as error,
        ):
            persistence.invalidate_approved_challenge(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                expected=self.approved,
                transitioned_at=T1_AT,
                invalidation_code=(ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED),
            )

        self.assertIsNone(error.exception.quarantine_hint)
        with self._connection() as connection:
            store = _store(connection)
            invalidated = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(invalidated)
            assert invalidated is not None
            self.assertEqual(invalidated.state.value, "invalidated")
            self.assertIs(
                invalidated.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            )

    def test_approved_invalidation_cas_has_exact_fresh_readback(self) -> None:
        invalidated = persistence.invalidate_approved_challenge(
            storage_provider=self._fresh_provider(),
            app_home=self.app_home,
            expected=self.approved,
            transitioned_at=T1_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )

        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            invalidated,
        )
        self.assertEqual(invalidated.state.value, "invalidated")
        self.assertIs(
            invalidated.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )
        with self._connection() as connection:
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_t2_fresh_readback_failure_is_unknown_with_exact_hint(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = self._persist_t2(t1)
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "inspect_operation",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError) as error,
        ):
            persistence.confirm_t2(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                receipt=receipt,
            )

        self._assert_quarantine_hint(error.exception)


if __name__ == "__main__":
    unittest.main()
