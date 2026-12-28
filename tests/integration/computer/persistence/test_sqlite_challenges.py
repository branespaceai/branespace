from __future__ import annotations

import unittest
from contextlib import closing, nullcontext
from threading import Event as ThreadEvent
from threading import Thread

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
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
)
from tests.support.computer.persistence.sqlite import (
    NOW,
    ONE_MINUTE_LATER,
    TWO_MINUTES_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
    _uuid,
)


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def _approve_resource_challenge(
        self, challenge_id: int, resource: str, *, authority_scope: str | None = None
    ) -> ComputerSupervisedChallenge:
        challenge = _prepared_challenge(
            challenge_id, authority_scope=authority_scope, physical_resource_lock_id=resource
        )
        return self._approve(self._prepare(challenge), now=ONE_MINUTE_LATER)

    def test_quarantine_precedes_prepared_replacement_and_preserves_existing(self) -> None:
        self._assert_quarantine_preserves_existing(source_id=18, approve_existing=False)

    def test_quarantine_precedes_approved_tuple_and_preserves_existing(self) -> None:
        self._assert_quarantine_preserves_existing(source_id=23, approve_existing=True)

    def _assert_quarantine_preserves_existing(
        self, *, source_id: int, approve_existing: bool
    ) -> None:
        state = "approved" if approve_existing else "prepared"
        physical_resource = f"{state}-precedence"
        source = self._prepare(
            _prepared_challenge(
                source_id,
                authority_scope=f"app_home:/tmp/{state}-source",
                physical_resource_lock_id=physical_resource,
            )
        )
        existing = self._prepare(
            _prepared_challenge(
                source_id + 1,
                authority_scope=f"app_home:/tmp/{state}-existing",
                physical_resource_lock_id=physical_resource,
            )
        )
        approved_source = self._approve(source, now=ONE_MINUTE_LATER)
        if approve_existing:
            existing = self._approve(existing, now=ONE_MINUTE_LATER)
        self._record_intent(
            approved_source,
            authority_id=_uuid(source_id * 1_000 + 1),
            operation_id=_uuid(source_id * 1_000 + 2),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            source_id + 2,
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

    def _prepare_during_intent(
        self,
        source: ComputerSupervisedChallenge,
        candidate: ComputerSupervisedChallenge,
        *,
        authority_id: int,
        operation_id: int,
        rollback: bool,
    ) -> ComputerChallengePreparationResult:
        worker_ready = ThreadEvent()
        start_prepare = ThreadEvent()
        writer_requested = ThreadEvent()
        worker_done = ThreadEvent()
        observed: dict[str, object] = {}

        def prepare_from_other_connection() -> None:
            try:
                with closing(connect_existing_database(database_path(self.app_home))) as connection:
                    transactions = SQLiteUnitOfWork(connection)
                    store = SQLiteComputerExecutionStore(
                        connection,
                        transactions=transactions,
                    )
                    worker_ready.set()
                    if not start_prepare.wait(5):
                        observed["error"] = RuntimeError("prepare start was not released")
                        return
                    # The unit of work may serialize before issuing native BEGIN.
                    writer_requested.set()
                    with transactions.transaction() as scope:
                        observed["result"] = store.prepare_challenge(
                            scope=scope,
                            challenge=candidate,
                            now=TWO_MINUTES_LATER,
                        )
            except BaseException as exc:
                observed["error"] = exc
            finally:
                worker_done.set()

        worker = Thread(target=prepare_from_other_connection, daemon=True)
        try:
            worker.start()
            self.assertTrue(worker_ready.wait(5))
            with (
                self.assertRaisesRegex(RuntimeError, "force T1 rollback")
                if rollback
                else nullcontext(),
                self.transactions.transaction() as scope,
            ):
                self._record_intent_in_scope(
                    scope=scope,
                    approved=source,
                    authority_id=_uuid(authority_id),
                    operation_id=_uuid(operation_id),
                    recorded_at=ONE_MINUTE_LATER,
                )
                start_prepare.set()
                self.assertTrue(writer_requested.wait(5))
                self.assertFalse(worker_done.wait(0.05))
                if rollback:
                    raise RuntimeError("force T1 rollback")
        finally:
            start_prepare.set()
            if worker.ident is not None:
                worker_done.wait(5)
                worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", observed)
        result = observed.get("result")
        self.assertIsInstance(result, ComputerChallengePreparationResult)
        assert isinstance(result, ComputerChallengePreparationResult)
        return result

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
        counts_sql = """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM events) AS events
            """
        counts_before = self.connection.execute(counts_sql).fetchone()

        with self.assertRaises(ComputerExecutionPersistenceError):
            self._prepare_result(candidate, now=ONE_MINUTE_LATER)

        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        counts_after = self.connection.execute(counts_sql).fetchone()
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


if __name__ == "__main__":
    unittest.main()
