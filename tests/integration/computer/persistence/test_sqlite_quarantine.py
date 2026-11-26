from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from tests.support.computer.persistence.sqlite import (
    NOW,
    ONE_MINUTE_LATER,
    TWO_MINUTES_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _digest,
    _prepared_challenge,
    _uuid,
)


class SelectedQuarantineReadTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    initialize_storage = staticmethod(initialize_selected_core)

    def test_selected_reader_observes_an_intent_after_a_proven_empty_inventory(self):
        selected = select_core_storage(self.app_home)
        self.addCleanup(selected.close)
        provider = selected.conversation_storage()

        def locks():
            with (
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                return session.computer_quarantine.list_quarantining_physical_resource_lock_ids()

        self.assertEqual(locks(), ())
        approved = self._approve(self._prepare(_prepared_challenge(695)), now=ONE_MINUTE_LATER)
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(695_001),
            operation_id=_uuid(695_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.assertEqual(locks(), (operation.physical_resource_lock_id,))
        # Reproduce an incomplete external restore with only canonical intent left.
        self.connection.execute("PRAGMA foreign_keys = OFF")
        try:
            self.connection.execute(
                "DELETE FROM computer_execution_operations WHERE operation_id = ?",
                (operation.operation_id,),
            )
        finally:
            self.connection.execute("PRAGMA foreign_keys = ON")
        self.assertEqual(locks(), (operation.physical_resource_lock_id,))


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def test_quarantine_lists_use_canonical_locks_and_deduplicate_in_event_order(
        self,
    ) -> None:
        shared_resource = "shared-quarantine-resource"
        first = self._approve(
            self._prepare(
                _prepared_challenge(
                    701,
                    physical_resource_lock_id=shared_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first,
            authority_id=_uuid(701_001),
            operation_id=_uuid(701_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        first_terminal, _ = self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    702,
                    issued_at=TWO_MINUTES_LATER,
                    physical_resource_lock_id=shared_resource,
                ),
                now=TWO_MINUTES_LATER,
            ),
            now=TWO_MINUTES_LATER,
        )
        _, _, second_operation, _ = self._record_intent(
            second,
            authority_id=_uuid(702_001),
            operation_id=_uuid(702_002),
            recorded_at=TWO_MINUTES_LATER,
        )

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (second_operation.physical_resource_lock_id,),
        )
        self.assertEqual(
            self.store.list_quarantining_operations(),
            (second_operation,),
        )

        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET provider_outcome = 'completed'
            WHERE operation_id = ?
            """,
            (first_terminal.operation_id,),
        )
        corrupt_first = self.store.get_operation(first_terminal.operation_id)
        assert corrupt_first is not None
        moved_lock = _digest(702_999)
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET physical_resource_lock_id = ?
            WHERE operation_id = ?
            """,
            (moved_lock, second_operation.operation_id),
        )
        moved_second = self.store.get_operation(second_operation.operation_id)
        assert moved_second is not None

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (first_intent.physical_resource_lock_id,),
        )
        self.assertNotEqual(
            first_intent.physical_resource_lock_id,
            moved_second.physical_resource_lock_id,
        )
        self.assertEqual(
            self.store.list_quarantining_operations(),
            (corrupt_first, moved_second),
        )

    def test_corrupt_terminal_projection_remains_quarantining_and_blocks_reuse(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(71)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(72)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(71_001),
            operation_id=_uuid(71_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        invalid_terminal = self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload={},
        )
        terminal = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=invalid_terminal.id,
            provider_outcome="launch_failed",
            recorded_at=TWO_MINUTES_LATER,
        )
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET state = ?, terminal_event_id = ?, provider_outcome = ?, updated_at = ?
            WHERE operation_id = ?
            """,
            (
                terminal.state.value,
                terminal.terminal_event_id,
                terminal.provider_outcome,
                terminal.updated_at,
                terminal.operation_id,
            ),
        )

        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            terminal,
        )

        candidate = _prepared_challenge(720)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionResourceLockedError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(72_001),
                operation_id=_uuid(72_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_moved_intent_projection_remains_owned_by_its_canonical_event_lock(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(73)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(74)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(73_001),
            operation_id=_uuid(73_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        moved_lock = _digest(73_999)
        self.assertNotEqual(moved_lock, operation.physical_resource_lock_id)
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET physical_resource_lock_id = ?
            WHERE operation_id = ?
            """,
            (moved_lock, operation.operation_id),
        )
        moved = self.store.get_operation(operation.operation_id)
        assert moved is not None

        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            moved,
        )
        candidate = _prepared_challenge(740)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionResourceLockedError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(74_001),
                operation_id=_uuid(74_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_deleted_intent_projection_remains_quarantining_after_restart(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(75)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(76)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(75_001),
            operation_id=_uuid(75_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute(
            "DELETE FROM computer_execution_operations WHERE operation_id = ?",
            (operation.operation_id,),
        )
        self.connection.execute("PRAGMA foreign_keys = ON")

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "canonical computer execution intent lacks its operation projection",
        ):
            self.store.list_quarantining_operations()
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "canonical computer execution intent lacks its operation projection",
        ):
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            )

        candidate = _prepared_challenge(760)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionPersistenceError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(76_001),
                operation_id=_uuid(76_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_corrupt_direct_sql_evidence_fails_closed_on_read(self) -> None:
        challenge = self._prepare(_prepared_challenge(80))
        self.connection.execute("PRAGMA ignore_check_constraints = ON")
        self.connection.execute(
            """
            UPDATE computer_supervised_challenges
            SET binding_digest = 'not-a-digest'
            WHERE challenge_id = ?
            """,
            (challenge.challenge_id,),
        )
        self.connection.execute("PRAGMA ignore_check_constraints = OFF")

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "durable supervised challenge is invalid",
        ):
            self.store.get_challenge(challenge.challenge_id)

    def test_invalid_timestamp_direct_write_is_rejected_by_sqlite(self) -> None:
        challenge = self._prepare(_prepared_challenge(81))
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                UPDATE computer_supervised_challenges
                SET issued_at = 'not-a-time'
                WHERE challenge_id = ?
                """,
                (challenge.challenge_id,),
            )


class ComputerExecutionMigrationRestartTests(unittest.TestCase):
    def test_exact_records_survive_a_fresh_database_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(connection, transactions=transactions)
                challenge = _prepared_challenge(90)
                with transactions.transaction() as scope:
                    result = store.prepare_challenge(
                        scope=scope,
                        challenge=challenge,
                        now=NOW,
                    )
                self.assertEqual(result.challenge, challenge)

            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(connection, transactions=transactions)
                self.assertEqual(store.get_challenge(challenge.challenge_id), challenge)


if __name__ == "__main__":
    unittest.main()
