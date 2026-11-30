from __future__ import annotations

import ast
import inspect
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    CommandIdempotencyOutcomeUnknown,
    complete_command_idempotency,
    fail_command_idempotency,
    read_command_idempotency,
    reserve_command_idempotency,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions import write_queue
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    LATER,
    NOW,
    command_scope,
    digest_for,
    reserved_record,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class CommandIdempotencyAppServiceTests(unittest.TestCase):
    def test_receipt_commands_require_storage_interface_without_home_lookup(self):
        for command in (
            reserve_command_idempotency,
            read_command_idempotency,
            complete_command_idempotency,
            fail_command_idempotency,
        ):
            with self.subTest(command=command.__name__):
                parameters = inspect.signature(command).parameters
                self.assertEqual(parameters["storage_provider"].default, inspect.Parameter.empty)
                self.assertNotIn("home", parameters)

    def test_receipt_owner_has_no_adapter_or_selection_imports(self):
        from branespace.app.services.governance.local_access.command_idempotency import commands

        tree = ast.parse(inspect.getsource(commands))
        prohibited = (
            "branespace.data_layer",
            "branespace.bootstrap",
            "branespace.app.runtime.storage",
        )
        phase_reader_check = (
            "branespace.app.runtime.storage.managed_history.has_native_phase_reader"
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                # This predicate verifies the provider already passed to the owner.
                if name != phase_reader_check:
                    self.assertFalse(name.startswith(prohibited), name)

    def _reserve(self, app_home, scope):
        return reserved_record(
            reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )
        )

    def _complete(self, app_home, scope, expected):
        return complete_command_idempotency(
            storage_provider=sqlite_storage_provider(app_home),
            expected_reservation=expected,
            scope=scope,
            idempotency_key="request-1",
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            now=LATER,
        )

    def test_app_service_reserve_does_not_create_missing_home_or_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            scope = command_scope()

            with self.assertRaisesRegex(
                CommandIdempotencyCommandError, "persistence is unavailable"
            ):
                reserve_command_idempotency(
                    storage_provider=sqlite_storage_provider(app_home),
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

            self.assertFalse(app_home.exists())

    def test_app_service_reserve_uses_existing_database_and_passes_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope(requested_provider_id="provider.requested")

            result = reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                now=NOW,
                expires_at=EXPIRES_AT,
            )

        self.assertEqual(result.state, CommandIdempotencyReservationState.RESERVED)
        self.assertIsNotNone(result.record)
        assert result.record is not None
        self.assertEqual(result.record.selected_provider_id, "provider.selected")
        self.assertEqual(result.record.invocation_id, "invocation-1")

    def test_app_service_duplicate_reserve_does_not_overwrite_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope(requested_provider_id="provider.requested")
            digest = digest_for(scope, value=1)
            reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest,
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            duplicate = reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest,
                selected_provider_id="provider.other",
                invocation_id="invocation-2",
                now=LATER,
                expires_at=EXPIRES_AT,
            )

        self.assertEqual(
            duplicate.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertIsNotNone(duplicate.record)
        assert duplicate.record is not None
        self.assertEqual(duplicate.record.selected_provider_id, "provider.selected")
        self.assertEqual(duplicate.record.invocation_id, "invocation-1")

    def test_app_service_complete_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            reservation = reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            completed = complete_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                expected_reservation=reserved_record(reservation),
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id="event-1",
                trace_event_sequence=7,
                now=LATER,
            )

        self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(completed.selected_provider_id, "provider.selected")
        self.assertEqual(completed.trace_event_sequence, 7)

    def test_app_service_fail_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            reservation = reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            failed = fail_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                expected_reservation=reserved_record(reservation),
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category="provider_invocation",
                failure_reason="provider_failed",
                now=LATER,
            )

        self.assertEqual(failed.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(failed.failure_category, "provider_invocation")
        self.assertEqual(failed.failure_reason, "provider_failed")

    def test_app_service_translates_a_stale_finalizer_to_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            reservation = reserve_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )
            expected = reservation.record
            complete_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                expected_reservation=expected,
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                now=LATER,
            )

            with self.assertRaisesRegex(
                CommandIdempotencyCommandError,
                "persistence is unavailable",
            ):
                complete_command_idempotency(
                    storage_provider=sqlite_storage_provider(app_home),
                    expected_reservation=expected,
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id=None,
                    invocation_id=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now="2026-06-24T10:00:02Z",
                )

    def test_completion_is_not_overtaken_by_a_later_cooperating_writer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            expected = self._reserve(app_home, scope)
            db_path = database_path(app_home)
            key = str(db_path.resolve())
            raw_update_started, later_entered, completion_finished = Event(), Event(), Event()
            registry = write_queue._registry

            def wait_for_tickets(count, *, raw_update_is_ready=False):
                with registry.condition:
                    self.assertTrue(
                        registry.condition.wait_for(
                            lambda: (
                                (
                                    key in registry.entries
                                    and len(registry.entries[key].tickets) >= count
                                )
                                or (raw_update_is_ready and raw_update_started.is_set())
                            ),
                            timeout=1,
                        ),
                        "writer fixture did not reach its controlled handoff",
                    )

            def receipt_connection(path, **kwargs):
                connection = connect_existing_database(path, **kwargs)
                connection.execute("PRAGMA busy_timeout = 500")

                def before_statement(statement):
                    if not connection.in_transaction and statement.strip().startswith(
                        "UPDATE command_idempotency"
                    ):
                        # Model preemption immediately before an unadmitted
                        # autocommit write. No SQL result or failure is mocked.
                        raw_update_started.set()
                        with registry.condition:
                            registry.condition.notify_all()
                        later_entered.wait(2)

                connection.set_trace_callback(before_statement)
                return connection

            def complete():
                try:
                    return self._complete(app_home, scope, expected)
                finally:
                    completion_finished.set()

            def later_writer():
                with (
                    closing(connect_existing_database(db_path)) as connection,
                    SQLiteUnitOfWork(connection).transaction(),
                ):
                    # A later turn may own the writer for a long time. Its
                    # read must already see the preceding receipt committed.
                    observed = read_command_idempotency(
                        storage_provider=sqlite_storage_provider(app_home),
                        scope=scope,
                        idempotency_key="request-1",
                    )
                    later_entered.set()
                    self.assertTrue(completion_finished.wait(2))
                    return observed

            with (
                closing(connect_existing_database(db_path)) as holder,
                ThreadPoolExecutor(max_workers=2) as executor,
                patch(
                    "branespace.data_layer.sqlite.database.manager.connect_existing_database",
                    receipt_connection,
                ),
            ):
                with SQLiteUnitOfWork(holder).transaction():
                    completion = executor.submit(complete)
                    wait_for_tickets(2, raw_update_is_ready=True)
                    later = executor.submit(later_writer)
                    wait_for_tickets(2 if raw_update_started.is_set() else 3)
                self.assertEqual(
                    completion.result(timeout=2).state,
                    CommandIdempotencyRecordState.COMPLETED,
                )
                self.assertEqual(
                    later.result(timeout=2).state,
                    CommandIdempotencyRecordState.COMPLETED,
                )

    def test_receipt_read_does_not_need_writer_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            expected = self._reserve(app_home, scope)
            with (
                closing(connect_existing_database(database_path(app_home))) as holder,
                SQLiteUnitOfWork(holder).transaction(),
            ):
                self.assertEqual(
                    read_command_idempotency(
                        storage_provider=sqlite_storage_provider(app_home),
                        scope=scope,
                        idempotency_key="request-1",
                    ),
                    expected,
                )

    def test_lost_receipt_commit_acknowledgement_remains_a_command_error(self) -> None:
        original = SQLiteUnitOfWork.transaction

        @contextmanager
        def lost_commit_acknowledgement(owner, *, defer_unstarted=False):
            with original(owner, defer_unstarted=defer_unstarted) as transaction:
                yield transaction
            raise TransactionCommitOutcomeUnknownError("lost receipt acknowledgement")

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = command_scope()
            expected = self._reserve(app_home, scope)
            with (
                patch.object(SQLiteUnitOfWork, "transaction", lost_commit_acknowledgement),
                self.assertRaises(CommandIdempotencyOutcomeUnknown) as raised,
            ):
                self._complete(app_home, scope, expected)
            self.assertIsInstance(raised.exception.__cause__, TransactionCommitOutcomeUnknownError)
            completed = read_command_idempotency(
                storage_provider=sqlite_storage_provider(app_home),
                scope=scope,
                idempotency_key="request-1",
            )
            self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
            with self.assertRaisesRegex(
                CommandIdempotencyCommandError, "persistence is unavailable"
            ):
                self._complete(app_home, scope, expected)


if __name__ == "__main__":
    unittest.main()
