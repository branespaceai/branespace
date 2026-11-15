from __future__ import annotations

import unittest

from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    build_computer_execution_terminal_fact,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    consume_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from tests.support.computer.persistence.sqlite import (
    _PROVENANCE_BY_CHALLENGE_ID,
    ONE_MINUTE_LATER,
    TWO_MINUTES_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _digest,
    _prepared_challenge,
    _uuid,
)


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def test_intent_operation_round_trips_and_reconstructs_restart_quarantine(self) -> None:
        prepared = self._prepare(_prepared_challenge(50))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        _, authority, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(50_001),
            operation_id=_uuid(50_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.assertEqual(self.store.get_authority(authority.authority_id), authority)
        self.assertEqual(self.store.get_operation(operation.operation_id), operation)

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)
        unresolved = self.store.get_unresolved_operation_by_physical_resource_lock(
            operation.physical_resource_lock_id
        )
        self.assertEqual(unresolved, operation)

    def test_operation_inspection_reconstructs_exact_event_backed_provenance(self) -> None:
        prepared = self._prepare(_prepared_challenge(51))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        consumed, authority, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(51_001),
            operation_id=_uuid(51_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]

        intent_inspection = self.store.inspect_operation(operation.operation_id)
        self.assertIsNotNone(intent_inspection)
        assert intent_inspection is not None
        self.assertEqual(intent_inspection.operation, operation)
        self.assertEqual(intent_inspection.authority, authority)
        self.assertEqual(intent_inspection.binding, binding)
        self.assertEqual(intent_inspection.policy, policy)
        self.assertEqual(intent_inspection.limits, limits)
        self.assertFalse(intent_inspection.terminal_present)
        self.assertIsNotNone(intent_inspection.quarantine)
        assert intent_inspection.quarantine is not None
        self.assertEqual(
            intent_inspection.quarantine.physical_resource_lock_id,
            intent_fact.physical_resource_lock_id,
        )

        terminal, _ = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_inspection = self.store.inspect_operation(operation.operation_id)
        self.assertIsNotNone(terminal_inspection)
        assert terminal_inspection is not None
        self.assertEqual(terminal_inspection.operation, terminal)
        self.assertTrue(terminal_inspection.terminal_present)
        self.assertIsNone(terminal_inspection.quarantine)
        self.assertIsNone(self.store.inspect_operation(_uuid(51_999)))

    def test_operation_inspection_rejects_duplicate_canonical_intent_evidence(
        self,
    ) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(52)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(52_001),
            operation_id=_uuid(52_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=intent_fact.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "ambiguous canonical intent evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_operation_inspection_rejects_duplicate_canonical_terminal_evidence(
        self,
    ) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(53)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(53_001),
            operation_id=_uuid(53_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, terminal_event_id = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_event = self.events.get_event(terminal_event_id)
        assert terminal_event is not None
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=terminal_event.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "ambiguous canonical terminal evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_intent_inspection_rejects_unprojected_terminal_evidence(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(531)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(531_001),
            operation_id=_uuid(531_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, _, binding = _PROVENANCE_BY_CHALLENGE_ID[operation.challenge_id]
        terminal_fact = build_computer_execution_terminal_fact(
            intent=intent_fact,
            intent_event_id=operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=binding.contract_id,
            ),
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=terminal_fact.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "conflicting canonical terminal evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_terminal_proof_filters_operation_before_requiring_event_actor(self) -> None:
        first_approved = self._approve(
            self._prepare(_prepared_challenge(532)),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first_approved,
            authority_id=_uuid(532_001),
            operation_id=_uuid(532_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        first_terminal, _ = self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second_approved = self._approve(
            self._prepare(_prepared_challenge(533)),
            now=ONE_MINUTE_LATER,
        )
        _, _, second_operation, second_intent = self._record_intent(
            second_approved,
            authority_id=_uuid(533_001),
            operation_id=_uuid(533_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, _, second_binding = _PROVENANCE_BY_CHALLENGE_ID[second_operation.challenge_id]
        unrelated_terminal = build_computer_execution_terminal_fact(
            intent=second_intent,
            intent_event_id=second_operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=second_binding.contract_id,
            ),
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id="another.actor",
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=unrelated_terminal.payload,
        )

        inspection = self.store.inspect_operation(first_operation.operation_id)
        self.assertIsNotNone(inspection)
        assert inspection is not None
        self.assertEqual(inspection.operation, first_terminal)
        self.assertTrue(inspection.terminal_present)

    def test_terminal_proof_requires_canonical_event_sequence_after_intent(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(54)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(54_001),
            operation_id=_uuid(54_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, terminal_event_id = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_event = self.events.get_event(terminal_event_id)
        assert terminal_event is not None
        # Bypass native mutation guards only to construct an offline corrupt
        # fixture; canonical event-order validation must independently reject it.
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("DROP TRIGGER events_no_update")
        self.connection.execute(
            "UPDATE events SET sequence = ? WHERE id = ?",
            (terminal_event.sequence + 1, operation.intent_event_id),
        )
        self.connection.execute(
            """
            CREATE TRIGGER events_no_update
            BEFORE UPDATE ON events
            BEGIN
                SELECT RAISE(ABORT, 'events are append-only');
            END
            """
        )
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = ON")

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "does not follow its canonical intent",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_intent_projection_rejects_an_invalid_canonical_fact(self) -> None:
        prepared = self._prepare(_prepared_challenge(55))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ONE_MINUTE_LATER,
            authority_id=_uuid(55_001),
            operation_id=_uuid(55_002),
        )
        authority = seal_computer_supervised_authority(consumed)

        with (
            self.assertRaisesRegex(
                ComputerExecutionPersistenceError,
                "intent operation lacks its exact canonical fact",
            ),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=approved,
                replacement=consumed,
            )
            self.store.create_authority(scope=scope, authority=authority)
            invalid_intent = self.events.append(
                event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload={},
            )
            operation = create_intent_computer_execution_operation(
                challenge=consumed,
                authority=authority,
                intent_event_id=invalid_intent.id,
                http_idempotency_request_digest=None,
                recorded_at=ONE_MINUTE_LATER,
            )
            self.store.create_intent_operation(scope=scope, operation=operation)

        self.assertEqual(self.store.get_challenge(approved.challenge_id), approved)
        self.assertIsNone(self.store.get_authority(authority.authority_id))

    def test_terminal_projection_rejects_an_invalid_terminal_fact(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(56)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(56_001),
            operation_id=_uuid(56_002),
            recorded_at=ONE_MINUTE_LATER,
        )

        with (
            self.assertRaisesRegex(
                ComputerExecutionPersistenceError,
                "terminal operation lacks its exact canonical fact",
            ),
            self.transactions.transaction() as scope,
        ):
            invalid_terminal = self.events.append(
                event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload={},
            )
            replacement = terminalize_computer_execution_operation(
                operation,
                terminal_event_id=invalid_terminal.id,
                provider_outcome="launch_failed",
                recorded_at=TWO_MINUTES_LATER,
            )
            self.store.terminalize_operation(
                scope=scope,
                expected=operation,
                replacement=replacement,
            )

        self.assertEqual(self.store.get_operation(operation.operation_id), operation)
        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            operation,
        )

    def test_physical_resource_conflict_rolls_back_every_second_intent_write(self) -> None:
        physical_lock = _digest(777)
        first = self._approve(
            self._prepare(
                _prepared_challenge(
                    60,
                    authority_scope="app_home:/tmp/first",
                    physical_resource_lock_id=physical_lock,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    61,
                    authority_scope="app_home:/tmp/second",
                    physical_resource_lock_id=physical_lock,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        self._record_intent(
            first,
            authority_id=_uuid(60_001),
            operation_id=_uuid(60_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        event_count_before = self.connection.execute(
            "SELECT COUNT(*) AS count FROM events"
        ).fetchone()["count"]

        consumed = consume_computer_supervised_challenge(
            second,
            transitioned_at=TWO_MINUTES_LATER,
            authority_id=_uuid(61_001),
            operation_id=_uuid(61_002),
        )
        authority = seal_computer_supervised_authority(consumed)
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]
        intent_fact = build_computer_execution_intent_fact(
            challenge=consumed,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            http_idempotency_request_digest=None,
            recorded_at=TWO_MINUTES_LATER,
        )
        with (
            self.assertRaises(ComputerExecutionResourceLockedError),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=second,
                replacement=consumed,
            )
            self.store.create_authority(scope=scope, authority=authority)
            event = self.events.append(
                event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload=intent_fact.payload,
            )
            operation = create_intent_computer_execution_operation(
                challenge=consumed,
                authority=authority,
                intent_event_id=event.id,
                http_idempotency_request_digest=None,
                recorded_at=TWO_MINUTES_LATER,
            )
            self.store.create_intent_operation(scope=scope, operation=operation)

        self.assertEqual(self.store.get_challenge(second.challenge_id), second)
        self.assertIsNone(self.store.get_authority(authority.authority_id))
        self.assertIsNone(self.store.get_operation(consumed.operation_id or ""))
        event_count_after = self.connection.execute(
            "SELECT COUNT(*) AS count FROM events"
        ).fetchone()["count"]
        self.assertEqual(event_count_after, event_count_before)

    def test_terminalization_releases_the_partial_resource_lock(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(70)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(70_001),
            operation_id=_uuid(70_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        persisted, _ = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )

        self.assertEqual(persisted.state.value, "terminal_recorded")
        self.assertIsNone(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            )
        )


if __name__ == "__main__":
    unittest.main()
