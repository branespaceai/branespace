from __future__ import annotations

import unittest

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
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

    def _intent_with_second_approval(self, intent_id: int, second_id: int):
        approved = self._approve(
            self._prepare(_prepared_challenge(intent_id)), now=ONE_MINUTE_LATER
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(second_id)), now=ONE_MINUTE_LATER
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(intent_id * 1_000 + 1),
            operation_id=_uuid(intent_id * 1_000 + 2),
            recorded_at=ONE_MINUTE_LATER,
        )
        return operation, already_approved

    def _assert_reuse_blocked(
        self,
        already_approved,
        *,
        second_id: int,
        candidate_id: int,
        error: type[ComputerExecutionPersistenceError],
    ) -> None:
        candidate = _prepared_challenge(candidate_id)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(error):
            self._record_intent(
                already_approved,
                authority_id=_uuid(second_id * 1_000 + 1),
                operation_id=_uuid(second_id * 1_000 + 2),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_moved_intent_projection_remains_owned_by_its_canonical_event_lock(self) -> None:
        operation, already_approved = self._intent_with_second_approval(73, 74)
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
        self._assert_reuse_blocked(
            already_approved,
            second_id=74,
            candidate_id=740,
            error=ComputerExecutionResourceLockedError,
        )

    def test_deleted_intent_projection_remains_quarantining_after_restart(self) -> None:
        operation, already_approved = self._intent_with_second_approval(75, 76)
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute(
            "DELETE FROM computer_execution_operations WHERE operation_id = ?",
            (operation.operation_id,),
        )
        self.connection.execute("PRAGMA foreign_keys = ON")

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self._bind_stores()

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

        self._assert_reuse_blocked(
            already_approved,
            second_id=76,
            candidate_id=760,
            error=ComputerExecutionPersistenceError,
        )


if __name__ == "__main__":
    unittest.main()
