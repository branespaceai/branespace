from __future__ import annotations

import base64
import sqlite3
import tempfile
import unittest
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
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
)
from tests.support.computer.persistence.execution import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    EXPIRES_AT,
    OPERATION_ID,
    OTHER_AUTHORITY_ID,
    OTHER_OPERATION_ID,
    REQUEST_ARGUMENT_MARKER,
    REQUEST_CWD_MARKER,
    REQUEST_EXECUTABLE_MARKER,
    STDERR_MARKER,
    STDOUT_MARKER,
    T1_AT,
    T2_AT,
    T2_RETRY_AT,
    _approved_challenge,
    _commit_then_report_unknown,
    _http_idempotency,
    _response,
    _rollback_then_report_unknown,
    _row_count,
)


class ComputerExecutionPersistenceServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_selected_core(self.app_home)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            self.startup_events = SQLiteEventStore(connection).list_events()
        (
            self.approved,
            self.limits,
            self.policy,
            self.binding,
        ) = _approved_challenge(self.app_home)
        self.idempotency = _http_idempotency(self.approved)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _persist_t1_receipt(self) -> persistence.ComputerExecutionT1WriteReceipt:
        result = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=self.idempotency,
        )
        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        return result.receipt

    def _persist_and_confirm_t1(
        self,
    ) -> persistence.ComputerExecutionT1Confirmation:
        return persistence.confirm_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            receipt=self._persist_t1_receipt(),
        )

    def test_http_idempotency_capsule_snapshots_and_validates_inputs(self) -> None:
        scope = self.idempotency.scope
        snapshot = persistence.ComputerExecutionHttpIdempotency(
            scope=scope,
            idempotency_key=self.idempotency.idempotency_key,
            request_digest=self.idempotency.request_digest,
            now=self.idempotency.now,
            expires_at=self.idempotency.expires_at,
        )

        self.assertEqual(snapshot.scope, scope)
        self.assertIsNot(snapshot.scope, scope)
        with self.assertRaises(ValueError):
            persistence.ComputerExecutionHttpIdempotency(
                scope=scope,
                idempotency_key=self.idempotency.idempotency_key,
                request_digest=self.idempotency.request_digest,
                now="2026-07-22T12:00:02.000Z",
                expires_at=self.idempotency.expires_at,
            )
        with self.assertRaises(ValueError):
            persistence.ComputerExecutionHttpIdempotency(
                scope=scope,
                idempotency_key=self.idempotency.idempotency_key,
                request_digest=self.idempotency.request_digest,
                now=self.idempotency.now,
                expires_at=self.idempotency.now,
            )

    def test_http_t1_t2_use_fresh_readbacks_and_persist_only_bounded_metadata(
        self,
    ) -> None:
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
            t1 = self._persist_and_confirm_t1()
            in_progress = persistence.classify_http_duplicate(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge=self.approved,
                idempotency=self.idempotency,
            )
            t2_receipt = persistence.persist_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )
            t2 = persistence.confirm_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                receipt=t2_receipt,
            )
            completed = persistence.classify_http_duplicate(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge=self.approved,
                idempotency=self.idempotency,
            )

        self.assertGreaterEqual(len(opened_connections), 6)
        self.assertEqual(
            len({id(connection) for connection in opened_connections}),
            len(opened_connections),
        )
        for connection in opened_connections:
            with (
                self.subTest(connection=id(connection)),
                self.assertRaises(sqlite3.ProgrammingError),
            ):
                connection.execute("SELECT 1")

        self.assertIs(
            in_progress.classification,
            persistence.ComputerExecutionDuplicateClassification.IN_PROGRESS,
        )
        self.assertIsNotNone(in_progress.record)
        assert in_progress.record is not None
        self.assertIs(in_progress.record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertIsNone(in_progress.record.selected_provider_id)
        self.assertEqual(in_progress.record.invocation_id, OPERATION_ID)
        self.assertIsNone(in_progress.record.trace_event_id)
        self.assertIsNone(in_progress.record.trace_event_sequence)

        self.assertTrue(t2.inspection.terminal_present)
        self.assertEqual(t2.inspection.operation, t2_receipt.operation)
        self.assertIs(
            completed.classification,
            persistence.ComputerExecutionDuplicateClassification.COMPLETED,
        )
        self.assertIsNotNone(completed.record)
        assert completed.record is not None
        self.assertIs(completed.record.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertIsNone(completed.record.selected_provider_id)
        self.assertEqual(completed.record.invocation_id, OPERATION_ID)
        self.assertEqual(completed.record.trace_event_id, t2_receipt.terminal_event.id)
        self.assertEqual(
            completed.record.trace_event_sequence,
            t2_receipt.terminal_event.sequence,
        )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection).list_events()
            self.assertEqual(events[: len(self.startup_events)], self.startup_events)
            operation_events = events[len(self.startup_events) :]
            self.assertEqual(
                tuple(event.event_type for event in operation_events),
                (
                    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                ),
            )
            payloads = tuple(event.payload for event in operation_events)
            self.assertTrue(all(not payload["request_content_persisted"] for payload in payloads))
            self.assertTrue(all(not payload["response_content_persisted"] for payload in payloads))

            durable_values: list[str] = []
            for table in (
                "events",
                "computer_supervised_challenges",
                "computer_supervised_authorities",
                "computer_execution_operations",
                "command_idempotency",
            ):
                for row in connection.execute(f"SELECT * FROM {table}"):
                    durable_values.extend(str(value) for value in row if value is not None)
        durable_text = "\n".join(durable_values)
        forbidden_markers = (
            REQUEST_EXECUTABLE_MARKER,
            REQUEST_ARGUMENT_MARKER,
            REQUEST_CWD_MARKER,
            STDOUT_MARKER.decode("ascii"),
            STDERR_MARKER.decode("ascii"),
            base64.b64encode(STDOUT_MARKER).decode("ascii"),
            base64.b64encode(STDERR_MARKER).decode("ascii"),
        )
        for marker in forbidden_markers:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, durable_text)

    def test_expired_http_idempotency_row_classifies_absent(self) -> None:
        self._persist_and_confirm_t1()
        expired_view = _http_idempotency(
            self.approved,
            now="2026-07-24T12:00:00Z",
            expires_at="2026-07-25T12:00:00Z",
        )

        classification = persistence.classify_http_duplicate(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            challenge=self.approved,
            idempotency=expired_view,
        )

        self.assertIs(
            classification.classification,
            persistence.ComputerExecutionDuplicateClassification.ABSENT,
        )
        self.assertIsNone(classification.record)
        self.assertIsNone(classification.inspection)

    def test_t1_expiry_rolls_back_idempotency_then_persists_only_expiry(self) -> None:
        idempotency = _http_idempotency(
            self.approved,
            now=EXPIRES_AT,
            expires_at="2026-07-23T12:05:00Z",
        )

        result = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=EXPIRES_AT,
            http_idempotency=idempotency,
        )

        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.EXPIRED)
        self.assertIsNone(result.receipt)
        self.assertIsNone(result.idempotency_record)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_cli_t1_t2_never_create_idempotency_state(self) -> None:
        cli_home = ensure_home(Path(self._tmpdir.name) / ".branespace-cli")
        initialize_selected_core(cli_home)
        approved, limits, policy, binding = _approved_challenge(
            cli_home,
            command_origin="local.cli",
        )

        t1_result = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(cli_home)),
            app_home=cli_home,
            approved_challenge=approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=binding,
            policy=policy,
            limits=limits,
            recorded_at=T1_AT,
            http_idempotency=None,
        )
        self.assertIs(
            t1_result.state,
            persistence.ComputerExecutionT1PersistenceState.WRITTEN,
        )
        self.assertIsNotNone(t1_result.receipt)
        assert t1_result.receipt is not None
        self.assertIsNone(t1_result.receipt.idempotency_reservation)
        t1 = persistence.confirm_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(cli_home)),
            app_home=cli_home,
            receipt=t1_result.receipt,
        )
        t2_receipt = persistence.persist_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(cli_home)),
            app_home=cli_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        self.assertIsNone(t2_receipt.completed_idempotency)
        persistence.confirm_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(cli_home)),
            app_home=cli_home,
            receipt=t2_receipt,
        )

        with closing(connect_existing_database(database_path(cli_home))) as connection:
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_duplicate_race_with_missing_operation_fails_closed(self) -> None:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
            persistence.persist_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 1)

    def test_duplicate_t1_rolls_back_without_overwriting_first_admission(self) -> None:
        first = self._persist_and_confirm_t1()
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            counts_before = {
                table: _row_count(connection, table)
                for table in (
                    "events",
                    "computer_supervised_authorities",
                    "computer_execution_operations",
                    "command_idempotency",
                )
            }

        duplicate = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=OTHER_AUTHORITY_ID,
            operation_id=OTHER_OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=self.idempotency,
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
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            counts_after = {table: _row_count(connection, table) for table in counts_before}
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(
                store.get_challenge(CHALLENGE_ID),
                first.receipt.challenge,
            )
            self.assertIsNone(store.get_authority(OTHER_AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OTHER_OPERATION_ID))
        self.assertEqual(counts_after, counts_before)

    def test_t1_fault_after_intent_event_rolls_back_every_participant(self) -> None:
        fault_marker = "injected-t1-fault-marker"
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "create_intent_operation",
                autospec=True,
                side_effect=RuntimeError(fault_marker),
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError) as captured,
        ):
            persistence.persist_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertNotIn(fault_marker, str(captured.exception))
        self.assertNotIn(fault_marker, repr(captured.exception))
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(
                _row_count(connection, "computer_supervised_authorities"),
                0,
            )
            self.assertEqual(
                _row_count(connection, "computer_execution_operations"),
                0,
            )
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_t1_commit_acknowledgement_loss_is_unknown_with_durable_quarantine(
        self,
    ) -> None:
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
            persistence.persist_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)
            self.assertEqual(_row_count(connection, "events"), len(self.startup_events) + 1)
            idempotency = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(idempotency)
            assert idempotency is not None
            self.assertIs(idempotency.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_t1_post_commit_close_failure_is_unknown_not_unavailable(self) -> None:
        original_session = SQLiteConversationStorageProvider.session

        @contextmanager
        def close_failing_session(provider, **options):
            with original_session(provider, **options) as session:
                yield session
            raise RuntimeError("injected session close failure")

        with (
            patch.object(
                SQLiteConversationStorageProvider,
                "session",
                close_failing_session,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)

    def test_access_post_commit_close_failure_is_unknown_after_expiry(self) -> None:
        original_session = SQLiteConversationStorageProvider.session

        @contextmanager
        def close_failing_session(provider, **options):
            with original_session(provider, **options) as session:
                yield session
            raise RuntimeError("injected session close failure")

        with (
            patch.object(
                SQLiteConversationStorageProvider,
                "session",
                close_failing_session,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.access_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
                now=EXPIRES_AT,
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")

    def test_invalidation_post_commit_close_failure_is_unknown_after_write(self) -> None:
        original_session = SQLiteConversationStorageProvider.session

        @contextmanager
        def close_failing_session(provider, **options):
            with original_session(provider, **options) as session:
                yield session
            raise RuntimeError("injected session close failure")

        with (
            patch.object(
                SQLiteConversationStorageProvider,
                "session",
                close_failing_session,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.invalidate_approved_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                expected=self.approved,
                transitioned_at=T1_AT,
                invalidation_code=(ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED),
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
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
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            expected=self.approved,
            transitioned_at=T1_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )

        self.assertEqual(
            persistence.read_durable_challenge(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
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
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            self.assertEqual(SQLiteEventStore(connection).list_events(), self.startup_events)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_t1_fresh_readback_failure_is_unknown_with_exact_hint(self) -> None:
        receipt = self._persist_t1_receipt()
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "inspect_operation",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.confirm_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_t2_rollback_acknowledgement_loss_is_unknown_and_quarantined(self) -> None:
        t1 = self._persist_and_confirm_t1()
        fault_marker = "injected-t2-fault-marker"
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteCommandIdempotencyRegistry,
                "complete",
                autospec=True,
                side_effect=RuntimeError(fault_marker),
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )

        self.assertNotIn(fault_marker, str(captured.exception))
        self.assertNotIn(fault_marker, repr(captured.exception))
        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertIs(
                inspection.operation.state,
                ComputerExecutionOperationState.INTENT_RECORDED,
            )
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                0,
            )
            idempotency = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(idempotency)
            assert idempotency is not None
            self.assertIs(idempotency.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_t2_commit_acknowledgement_loss_is_unknown_without_second_write(
        self,
    ) -> None:
        t1 = self._persist_and_confirm_t1()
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
            persistence.persist_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertTrue(inspection.terminal_present)
            self.assertIsNone(inspection.quarantine)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                1,
            )
            completed = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(completed)
            assert completed is not None
            self.assertIs(completed.state, CommandIdempotencyRecordState.COMPLETED)

    def test_t2_fresh_readback_failure_is_unknown_with_exact_hint(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = persistence.persist_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "inspect_operation",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.confirm_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_second_terminal_is_refused_atomically(self) -> None:
        t1 = self._persist_and_confirm_t1()
        first_terminal = persistence.persist_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        first_confirmation = persistence.confirm_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            receipt=first_terminal,
        )
        self.assertTrue(first_confirmation.inspection.terminal_present)

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as second_terminal:
            persistence.persist_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_RETRY_AT,
            )
        self.assertEqual(
            second_terminal.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_operation(OPERATION_ID), first_terminal.operation)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                1,
            )
            completed = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertEqual(completed, first_terminal.completed_idempotency)
            self.assertIsNotNone(completed)
            assert completed is not None
            self.assertEqual(completed.trace_event_id, first_terminal.terminal_event.id)
            self.assertEqual(
                completed.trace_event_sequence,
                first_terminal.terminal_event.sequence,
            )


if __name__ == "__main__":
    unittest.main()
