from __future__ import annotations

import unittest
from dataclasses import fields
from threading import Event as ThreadEvent
from threading import Thread
from unittest.mock import patch

from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
)
from branespace.kernel.ports.computer.computer_executions import (
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from tests.support.computer.persistence.sqlite import (
    _PROVENANCE_BY_CHALLENGE_ID,
    FIVE_MINUTES_LATER,
    NOW,
    ONE_MINUTE_LATER,
    TWO_MINUTES_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _digest,
    _prepared_challenge,
    _timestamp,
    _uuid,
)


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def test_schema_has_exact_four_scalar_record_tables(self) -> None:
        expected_columns = {
            "computer_supervised_challenges": {
                field.name for field in fields(ComputerSupervisedChallenge)
            },
            "computer_supervised_authorities": {
                field.name for field in fields(ComputerSupervisedAuthority)
            },
            "computer_execution_operations": {
                field.name for field in fields(ComputerExecutionOperationRecord)
            },
            "computer_execution_physical_resource_reservations": {
                field.name for field in fields(ComputerExecutionPhysicalResourceReservation)
            },
        }
        tables = {
            row["name"]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'computer_%'"
            )
        }
        self.assertEqual(tables, set(expected_columns))
        for table, columns in expected_columns.items():
            with self.subTest(table=table):
                actual = {
                    row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")
                }
                self.assertEqual(actual, columns)
                self.assertFalse(any(column.endswith("_json") for column in actual))
        all_columns = set().union(*expected_columns.values())
        self.assertTrue(
            {
                "binding_digest",
                "policy_digest",
                "limits_digest",
                "plan_commitment",
                "request_schema_id",
                "provider_outcome",
            }
            <= all_columns
        )
        self.assertTrue(
            {
                "challenge_token",
                "token_hash",
                "request",
                "response",
                "binding",
                "policy",
                "limits",
                "quarantine",
                "executable",
                "arguments",
                "cwd",
                "stdout",
                "stderr",
                "exception",
            }.isdisjoint(all_columns)
        )
        release_trigger = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
            "AND name = 'computer_execution_direct_reservation_release'"
        ).fetchone()
        self.assertIsNotNone(release_trigger)
        assert release_trigger is not None
        self.assertIn(
            "physical_resource_lock_id = OLD.physical_resource_lock_id", release_trigger["sql"]
        )
        self.assertIn("operation_schema_id = OLD.schema_id", release_trigger["sql"])
        self.assertIn("operation_id = OLD.operation_id", release_trigger["sql"])
        self.assertIn("reserved_at = OLD.created_at", release_trigger["sql"])

    def test_schema_has_both_required_partial_unique_indexes(self) -> None:
        challenge_indexes = {
            row["name"]: row
            for row in self.connection.execute("PRAGMA index_list(computer_supervised_challenges)")
        }
        operation_indexes = {
            row["name"]: row
            for row in self.connection.execute("PRAGMA index_list(computer_execution_operations)")
        }
        challenge = challenge_indexes["computer_supervised_challenges_active_scope_resource_uq"]
        operation = operation_indexes["computer_execution_operations_unresolved_physical_lock_uq"]
        self.assertEqual((challenge["unique"], challenge["partial"]), (1, 1))
        self.assertEqual((operation["unique"], operation["partial"]), (1, 1))

    def test_challenge_preparation_result_is_exact_and_closed(self) -> None:
        challenge = _prepared_challenge(9)
        self.assertEqual(
            tuple(field.name for field in fields(ComputerChallengePreparationResult)),
            ("state", "challenge"),
        )
        self.assertEqual(
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=challenge,
            ),
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=challenge,
            ),
        )
        for state in (
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
            ComputerChallengePreparationState.APPROVED_EXISTS,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        ):
            with self.subTest(state=state):
                result = ComputerChallengePreparationResult(
                    state=state,
                    challenge=None,
                )
                self.assertIsNone(result.challenge)
                with self.assertRaisesRegex(
                    ComputerExecutionPersistenceError,
                    "non-prepared result cannot expose a challenge",
                ):
                    ComputerChallengePreparationResult(
                        state=state,
                        challenge=challenge,
                    )
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "prepared result requires one durable challenge",
        ):
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=None,
            )
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "challenge preparation state is invalid",
        ):
            ComputerChallengePreparationResult(  # type: ignore[arg-type]
                state="resource_quarantined",
                challenge=None,
            )

    def test_writes_reject_a_foreign_or_inactive_transaction_scope(self) -> None:
        challenge = _prepared_challenge(10)
        with self.assertRaises(TransactionScopeError):
            self.store.prepare_challenge(
                scope=TransactionScope(),
                challenge=challenge,
                now=NOW,
            )
        self.assertIsNone(self.store.get_challenge(challenge.challenge_id))
        with self.transactions.transaction() as ended_scope:
            pass
        with self.assertRaises(TransactionScopeError):
            self.store.prepare_challenge(
                scope=ended_scope,
                challenge=challenge,
                now=NOW,
            )

    def test_write_scope_must_protect_the_store_connection_itself(self) -> None:
        challenge = _prepared_challenge(10_001)
        foreign_connection = connect_existing_database(database_path(self.app_home))
        self.addCleanup(foreign_connection.close)
        foreign_transactions = SQLiteUnitOfWork(foreign_connection)
        mismatched_store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=foreign_transactions,
        )
        with (
            foreign_transactions.transaction() as scope,
            self.assertRaisesRegex(
                TransactionScopeError,
                "does not protect this SQLite connection",
            ),
        ):
            mismatched_store.prepare_challenge(
                scope=scope,
                challenge=challenge,
                now=NOW,
            )
        self.assertIsNone(self.store.get_challenge(challenge.challenge_id))

    def test_prepare_replaces_prepared_but_refuses_to_replace_approved(self) -> None:
        physical_lock = _digest(90)
        first = self._prepare(_prepared_challenge(11, physical_resource_lock_id=physical_lock))
        second = _prepared_challenge(
            12,
            issued_at=ONE_MINUTE_LATER,
            physical_resource_lock_id=physical_lock,
        )
        self._prepare(second)
        replaced = self.store.get_challenge(first.challenge_id)
        assert replaced is not None
        self.assertEqual(replaced.state, ComputerSupervisedChallengeState.INVALIDATED)
        self.assertEqual(
            replaced.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        approved = self._approve(second, now=ONE_MINUTE_LATER)
        third = _prepared_challenge(
            13,
            issued_at=TWO_MINUTES_LATER,
            physical_resource_lock_id=physical_lock,
        )
        with self.transactions.transaction() as scope:
            result = self.store.prepare_challenge(
                scope=scope,
                challenge=third,
                now=TWO_MINUTES_LATER,
            )
        self.assertEqual(result.state, ComputerChallengePreparationState.APPROVED_EXISTS)
        self.assertIsNone(result.challenge)
        self.assertEqual(self.store.get_challenge(approved.challenge_id), approved)
        self.assertIsNone(self.store.get_challenge(third.challenge_id))

    def test_prepare_returns_resource_quarantined_for_intent_without_terminal(
        self,
    ) -> None:
        physical_resource = "intent-only-quarantine"
        approved = self._approve(
            self._prepare(
                _prepared_challenge(
                    14,
                    authority_scope="app_home:/tmp/quarantine-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(14_001),
            operation_id=_uuid(14_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            15,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/quarantine-candidate",
            physical_resource_lock_id="intent-only-quarantine-alias",
        )
        _, _, source_binding = _PROVENANCE_BY_CHALLENGE_ID[approved.challenge_id]
        _, _, candidate_binding = _PROVENANCE_BY_CHALLENGE_ID[candidate.challenge_id]
        self.assertNotEqual(candidate.resource_reference, approved.resource_reference)
        self.assertNotEqual(
            candidate_binding.provider_resource_id,
            source_binding.provider_resource_id,
        )
        self.assertNotEqual(candidate.binding_digest, approved.binding_digest)
        self.assertEqual(
            candidate.physical_resource_lock_id,
            operation.physical_resource_lock_id,
        )
        counts_before = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM computer_supervised_authorities) AS authorities,
                (SELECT COUNT(*) FROM computer_execution_operations) AS operations,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()
        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        counts_after = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM computer_supervised_authorities) AS authorities,
                (SELECT COUNT(*) FROM computer_execution_operations) AS operations,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()
        self.assertEqual(dict(counts_after), dict(counts_before))

    def test_prepare_allows_resource_after_exact_terminal_proof(self) -> None:
        physical_resource = "terminal-release"
        approved = self._approve(
            self._prepare(
                _prepared_challenge(
                    16,
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent = self._record_intent(
            approved,
            authority_id=_uuid(16_001),
            operation_id=_uuid(16_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            operation,
            intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        candidate = _prepared_challenge(
            17,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/terminal-release-next",
            physical_resource_lock_id=physical_resource,
        )
        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, candidate)
        self.assertEqual(self.store.get_challenge(candidate.challenge_id), candidate)

    def test_prepare_pages_intent_and_terminal_evidence_without_losing_proof(
        self,
    ) -> None:
        three_minutes_later = _timestamp(NOW, seconds=180)
        four_minutes_later = _timestamp(NOW, seconds=240)
        first = self._approve(
            self._prepare(_prepared_challenge(160)),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first,
            authority_id=_uuid(160_001),
            operation_id=_uuid(160_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    161,
                    issued_at=TWO_MINUTES_LATER,
                ),
                now=TWO_MINUTES_LATER,
            ),
            now=TWO_MINUTES_LATER,
        )
        _, _, second_operation, second_intent = self._record_intent(
            second,
            authority_id=_uuid(161_001),
            operation_id=_uuid(161_002),
            recorded_at=TWO_MINUTES_LATER,
        )
        self._terminalize(
            second_operation,
            second_intent,
            recorded_at=three_minutes_later,
        )
        with patch(
            "branespace.data_layer.sqlite.computer_executions.store._EVENT_EVIDENCE_PAGE_SIZE",
            1,
        ):
            third = self._approve(
                self._prepare(
                    _prepared_challenge(
                        162,
                        issued_at=three_minutes_later,
                    ),
                    now=three_minutes_later,
                ),
                now=three_minutes_later,
            )
            self._record_intent(
                third,
                authority_id=_uuid(162_001),
                operation_id=_uuid(162_002),
                recorded_at=three_minutes_later,
            )
            candidate = _prepared_challenge(
                163,
                issued_at=four_minutes_later,
            )
            result = self._prepare_result(candidate, now=four_minutes_later)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_quarantine_precedes_prepared_replacement_and_preserves_existing(
        self,
    ) -> None:
        physical_resource = "prepared-precedence"
        source = self._prepare(
            _prepared_challenge(
                18,
                authority_scope="app_home:/tmp/prepared-source",
                physical_resource_lock_id=physical_resource,
            )
        )
        existing = self._prepare(
            _prepared_challenge(
                19,
                authority_scope="app_home:/tmp/prepared-existing",
                physical_resource_lock_id=physical_resource,
            )
        )
        approved_source = self._approve(source, now=ONE_MINUTE_LATER)
        self._record_intent(
            approved_source,
            authority_id=_uuid(18_001),
            operation_id=_uuid(18_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            20,
            issued_at=TWO_MINUTES_LATER,
            authority_scope=existing.authority_scope,
            physical_resource_lock_id=physical_resource,
        )
        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_quarantine_precedes_approved_tuple_and_preserves_existing(
        self,
    ) -> None:
        physical_resource = "approved-precedence"
        source = self._prepare(
            _prepared_challenge(
                23,
                authority_scope="app_home:/tmp/approved-source",
                physical_resource_lock_id=physical_resource,
            )
        )
        existing_base = self._prepare(
            _prepared_challenge(
                24,
                authority_scope="app_home:/tmp/approved-existing",
                physical_resource_lock_id=physical_resource,
            )
        )
        approved_source = self._approve(source, now=ONE_MINUTE_LATER)
        existing = self._approve(existing_base, now=ONE_MINUTE_LATER)
        self._record_intent(
            approved_source,
            authority_id=_uuid(23_001),
            operation_id=_uuid(23_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            25,
            issued_at=TWO_MINUTES_LATER,
            authority_scope=existing.authority_scope,
            physical_resource_lock_id=physical_resource,
        )
        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_expires_stale_active_state_before_quarantine_check(self) -> None:
        physical_resource = "expiry-before-quarantine"
        old_issued = "2026-07-22T11:50:00Z"
        source = self._prepare(
            _prepared_challenge(
                26,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-source",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        stale = self._prepare(
            _prepared_challenge(
                27,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-stale",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        approved_source = self._approve(
            source,
            now="2026-07-22T11:51:00Z",
        )
        self._record_intent(
            approved_source,
            authority_id=_uuid(26_001),
            operation_id=_uuid(26_002),
            recorded_at="2026-07-22T11:51:00Z",
        )
        candidate = _prepared_challenge(
            28,
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=NOW)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        expired = self.store.get_challenge(stale.challenge_id)
        assert expired is not None
        self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
        self.assertEqual(
            expired.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_observes_committed_intent_from_another_connection(self) -> None:
        physical_resource = "cross-connection-commit"
        source = self._approve(
            self._prepare(
                _prepared_challenge(
                    29,
                    authority_scope="app_home:/tmp/cross-connection-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            290,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/cross-connection-candidate",
            physical_resource_lock_id=physical_resource,
        )
        worker_ready = ThreadEvent()
        start_prepare = ThreadEvent()
        begin_dispatched = ThreadEvent()
        worker_done = ThreadEvent()
        observed: dict[str, object] = {}

        def prepare_from_other_connection() -> None:
            connection = connect_existing_database(database_path(self.app_home))
            try:
                connection.set_trace_callback(
                    lambda statement: (
                        begin_dispatched.set()
                        if statement.strip().upper() == "BEGIN IMMEDIATE"
                        else None
                    )
                )
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=transactions,
                )
                worker_ready.set()
                if not start_prepare.wait(5):
                    observed["error"] = RuntimeError("prepare start was not released")
                    return
                with transactions.transaction() as scope:
                    observed["result"] = store.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=TWO_MINUTES_LATER,
                    )
            except BaseException as exc:
                observed["error"] = exc
            finally:
                connection.close()
                worker_done.set()

        worker = Thread(target=prepare_from_other_connection, daemon=True)
        worker.start()
        try:
            self.assertTrue(worker_ready.wait(5))
            with self.transactions.transaction() as scope:
                self._record_intent_in_scope(
                    scope=scope,
                    approved=source,
                    authority_id=_uuid(29_001),
                    operation_id=_uuid(29_002),
                    recorded_at=ONE_MINUTE_LATER,
                )
                start_prepare.set()
                self.assertTrue(begin_dispatched.wait(5))
                self.assertFalse(worker_done.wait(0.05))
        finally:
            start_prepare.set()
            worker_done.wait(5)
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", observed)
        result = observed.get("result")
        self.assertIsInstance(result, ComputerChallengePreparationResult)
        assert isinstance(result, ComputerChallengePreparationResult)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_ignores_rolled_back_intent_from_another_connection(self) -> None:
        physical_resource = "cross-connection-rollback"
        source = self._approve(
            self._prepare(
                _prepared_challenge(
                    291,
                    authority_scope="app_home:/tmp/cross-rollback-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            292,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/cross-rollback-candidate",
            physical_resource_lock_id=physical_resource,
        )
        worker_ready = ThreadEvent()
        start_prepare = ThreadEvent()
        begin_dispatched = ThreadEvent()
        worker_done = ThreadEvent()
        observed: dict[str, object] = {}

        def prepare_from_other_connection() -> None:
            connection = connect_existing_database(database_path(self.app_home))
            try:
                connection.set_trace_callback(
                    lambda statement: (
                        begin_dispatched.set()
                        if statement.strip().upper() == "BEGIN IMMEDIATE"
                        else None
                    )
                )
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=transactions,
                )
                worker_ready.set()
                if not start_prepare.wait(5):
                    observed["error"] = RuntimeError("prepare start was not released")
                    return
                with transactions.transaction() as scope:
                    observed["result"] = store.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=TWO_MINUTES_LATER,
                    )
            except BaseException as exc:
                observed["error"] = exc
            finally:
                connection.close()
                worker_done.set()

        worker = Thread(target=prepare_from_other_connection, daemon=True)
        worker.start()
        try:
            self.assertTrue(worker_ready.wait(5))
            with (
                self.assertRaisesRegex(RuntimeError, "force T1 rollback"),
                self.transactions.transaction() as scope,
            ):
                self._record_intent_in_scope(
                    scope=scope,
                    approved=source,
                    authority_id=_uuid(291_001),
                    operation_id=_uuid(291_002),
                    recorded_at=ONE_MINUTE_LATER,
                )
                start_prepare.set()
                self.assertTrue(begin_dispatched.wait(5))
                self.assertFalse(worker_done.wait(0.05))
                raise RuntimeError("force T1 rollback")
        finally:
            start_prepare.set()
            worker_done.wait(5)
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", observed)
        result = observed.get("result")
        self.assertIsInstance(result, ComputerChallengePreparationResult)
        assert isinstance(result, ComputerChallengePreparationResult)
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, candidate)
        self.assertEqual(self.store.get_challenge(source.challenge_id), source)
        self.assertEqual(self.store.get_challenge(candidate.challenge_id), candidate)

    def test_prepare_fails_closed_without_mutation_on_malformed_intent_evidence(
        self,
    ) -> None:
        existing = self._prepare(
            _prepared_challenge(
                293,
                authority_scope="app_home:/tmp/malformed-evidence",
            )
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload={},
        )
        candidate = _prepared_challenge(
            294,
            issued_at=ONE_MINUTE_LATER,
            authority_scope=existing.authority_scope,
        )
        counts_before = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()

        with (
            self.assertRaises(ComputerExecutionPersistenceError),
            self.transactions.transaction() as scope,
        ):
            self.store.prepare_challenge(
                scope=scope,
                challenge=candidate,
                now=ONE_MINUTE_LATER,
            )

        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        counts_after = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()
        self.assertEqual(dict(counts_after), dict(counts_before))

    def test_prepare_expires_every_stale_active_state_before_insertion(self) -> None:
        old_issued = "2026-07-22T11:50:00Z"
        old_prepared = self._prepare(
            _prepared_challenge(20, issued_at=old_issued),
            now=old_issued,
        )
        old_approved_base = self._prepare(
            _prepared_challenge(21, issued_at=old_issued),
            now=old_issued,
        )
        old_approved = self._approve(
            old_approved_base,
            now="2026-07-22T11:51:00Z",
        )

        current = _prepared_challenge(22)
        self._prepare(current)

        expired_prepared = self.store.get_challenge(old_prepared.challenge_id)
        expired_approved = self.store.get_challenge(old_approved.challenge_id)
        assert expired_prepared is not None
        assert expired_approved is not None
        for expired in (expired_prepared, expired_approved):
            self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                expired.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode.EXPIRED,
            )
            self.assertEqual(expired.state_changed_at, NOW)
        self.assertIsNone(expired_prepared.approved_at)
        self.assertEqual(expired_approved.approved_at, old_approved.approved_at)

    def test_access_atomically_expires_prepared_and_approved_at_boundary(self) -> None:
        prepared = self._prepare(_prepared_challenge(30))
        approved_base = self._prepare(_prepared_challenge(31))
        approved = self._approve(approved_base, now=ONE_MINUTE_LATER)

        for challenge in (prepared, approved):
            with self.subTest(state=challenge.state):
                with self.transactions.transaction() as scope:
                    accessed = self.store.access_challenge(
                        scope=scope,
                        challenge_id=challenge.challenge_id,
                        now=FIVE_MINUTES_LATER,
                    )
                assert accessed is not None
                self.assertEqual(accessed.state, ComputerSupervisedChallengeState.EXPIRED)
                self.assertEqual(
                    accessed.invalidation_code,
                    ComputerSupervisedChallengeInvalidationCode.EXPIRED,
                )

    def test_compare_and_set_supports_same_second_and_rejects_replay(self) -> None:
        prepared = self._prepare(_prepared_challenge(40))
        approved = approve_computer_supervised_challenge(
            prepared,
            transitioned_at=prepared.issued_at,
        )
        with self.transactions.transaction() as scope:
            persisted = self.store.compare_and_set_challenge(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
        self.assertEqual(persisted.state_changed_at, prepared.state_changed_at)

        with (
            self.assertRaises(ComputerExecutionCompareAndSetError),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )

    def test_database_wide_active_limit_and_replacement_at_capacity(self) -> None:
        challenges = tuple(
            _prepared_challenge(
                1_000 + index,
                authority_scope=f"app_home:/tmp/brane-{index}",
            )
            for index in range(COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES)
        )
        with self.transactions.transaction() as scope:
            for challenge in challenges:
                result = self.store.prepare_challenge(
                    scope=scope,
                    challenge=challenge,
                    now=NOW,
                )
                self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
            blocked = self.store.prepare_challenge(
                scope=scope,
                challenge=_prepared_challenge(
                    2_000,
                    authority_scope="app_home:/tmp/over-limit",
                ),
                now=NOW,
            )
        self.assertEqual(
            blocked.state,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        )

        replaced = _prepared_challenge(
            2_001,
            issued_at=ONE_MINUTE_LATER,
            authority_scope=challenges[0].authority_scope,
            physical_resource_lock_id=challenges[0].physical_resource_lock_id,
        )
        with self.transactions.transaction() as scope:
            result = self.store.prepare_challenge(
                scope=scope,
                challenge=replaced,
                now=ONE_MINUTE_LATER,
            )
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        count = self.connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved')
            """
        ).fetchone()["count"]
        self.assertEqual(count, COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES)


if __name__ == "__main__":
    unittest.main()
