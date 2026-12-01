from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.app.services.computer_executions.direct import commands, lifecycle
from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerExecutionT1PersistenceState,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.computer_executions import SQLiteComputerExecutionStore
from branespace.data_layer.sqlite.database import manager as sqlite_database
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionDirectResultState,
)
from tests.support.computer.service.fixtures import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    OPERATION_ID,
    OUTPUT_MARKER,
    PROVIDER_EXCEPTION_MARKER,
    REQUEST_PATH_MARKER,
    _fixture,
)
from tests.support.computer.service.harnesses import (
    _Harness,
    _RaiseAfterPhysicalAcquire,
)


class ComputerExecutionRealDiskFullTests(unittest.TestCase):
    def test_sqlite_full_before_t1_commit_dispatches_no_provider_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            original_events = self._events(app_home)
            fixture = _fixture()
            self._persist_approved_challenge(app_home=app_home, fixture=fixture)
            self._install_real_full_disk_trigger(app_home)

            harness = _Harness(fixture)
            identities = iter((UUID(OPERATION_ID), UUID(AUTHORITY_ID)))
            service = commands.DirectSupervisedComputerExecutionService(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                catalog=harness.catalog,
                process_gates=harness.gates,
                utc_clock=harness.utc_clock,
                monotonic_ns=harness.monotonic_ns,
                uuid_factory=lambda: next(identities),
            )
            harness.last_service = service

            with (
                harness.installed(),
                patch.object(lifecycle, "persist_t1", side_effect=persistence.persist_t1),
                self._limit_new_writers(additional_pages=1),
                self._require_full_at(SQLiteCommandIdempotencyRegistry, "reserve"),
            ):
                result = service.execute_supervised(fixture.command)

            self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
            self.assertEqual(harness.handoff.invoke_count, 0)
            self.assertNotIn("handoff.invoke", harness.events)
            self.assertIn("handoff.close_pre_t1", harness.events)
            self.assertIn("physical.close_pre_t1", harness.events)

            with closing(connect_existing_database(database_path(app_home))) as connection:
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=SQLiteUnitOfWork(connection),
                )
                self.assertEqual(store.get_challenge(CHALLENGE_ID), fixture.approved_challenge)
                self.assertIsNone(store.get_authority(AUTHORITY_ID))
                self.assertIsNone(store.get_operation(OPERATION_ID))
                self.assertEqual(SQLiteEventStore(connection).list_events(), original_events)
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM command_idempotency").fetchone()[0],
                    0,
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM disk_pressure").fetchone()[0],
                    0,
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_sqlite_full_during_t2_preserves_intent_and_never_retries_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            original_events = self._events(app_home)
            fixture = _fixture()
            self._persist_approved_challenge(app_home=app_home, fixture=fixture)
            self._install_terminal_event_full_disk_trigger(app_home)

            harness = _Harness(fixture)
            identities = iter((UUID(OPERATION_ID), UUID(AUTHORITY_ID)))
            service = commands.DirectSupervisedComputerExecutionService(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                catalog=harness.catalog,
                process_gates=harness.gates,
                utc_clock=harness.utc_clock,
                monotonic_ns=harness.monotonic_ns,
                uuid_factory=lambda: next(identities),
            )
            harness.last_service = service

            with (
                harness.installed(),
                patch.object(lifecycle, "persist_t1", side_effect=persistence.persist_t1),
                patch.object(lifecycle, "confirm_t1", side_effect=persistence.confirm_t1),
                patch.object(lifecycle, "persist_t2", side_effect=persistence.persist_t2) as t2,
                patch.object(lifecycle, "confirm_t2", side_effect=persistence.confirm_t2),
                self._limit_new_writers(additional_pages=16),
                self._require_full_at(SQLiteEventStore, "append"),
            ):
                result = service.execute_supervised(fixture.command)

            self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
            self.assertEqual(result.operation_id, OPERATION_ID)
            self.assertIsNone(result.provider_response)
            self.assertEqual(harness.handoff.invoke_count, 1)
            self.assertEqual(t2.call_count, 1)
            self.assertIn("physical.quarantine", harness.events)
            self.assertIn("catalog.retain_quarantine", harness.events)
            self.assertIn("physical.abandon", harness.events)

            with closing(connect_existing_database(database_path(app_home))) as connection:
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=SQLiteUnitOfWork(connection),
                )
                inspection = store.inspect_operation(OPERATION_ID)
                self.assertIsNotNone(inspection)
                assert inspection is not None
                self.assertFalse(inspection.terminal_present)
                self.assertIsNotNone(inspection.quarantine)
                events = SQLiteEventStore(connection).list_events()
                self.assertEqual(events[:-1], original_events)
                self.assertEqual(
                    events[-1].event_type, COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE
                )
                idempotency = connection.execute(
                    "SELECT state, invocation_id FROM command_idempotency"
                ).fetchone()
                self.assertIsNotNone(idempotency)
                assert idempotency is not None
                self.assertEqual(tuple(idempotency), ("in_progress", OPERATION_ID))
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM disk_pressure").fetchone()[0],
                    0,
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    @staticmethod
    def _persist_approved_challenge(*, app_home: Path, fixture: object) -> None:
        prepared = fixture.prepared_challenge
        approved = fixture.approved_challenge
        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                receipt = store.prepare_challenge(
                    scope=scope,
                    challenge=prepared,
                    now=prepared.issued_at,
                )
                if receipt.challenge != prepared:
                    raise AssertionError("prepared challenge did not persist exactly")
                persisted = store.compare_and_set_challenge(
                    scope=scope,
                    expected=prepared,
                    replacement=approved,
                )
                if persisted != approved:
                    raise AssertionError("approved challenge did not persist exactly")

    @staticmethod
    def _install_real_full_disk_trigger(app_home: Path) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            connection.execute("CREATE TABLE disk_pressure (payload BLOB NOT NULL)")
            connection.execute(
                """
                CREATE TRIGGER command_idempotency_disk_full
                BEFORE INSERT ON command_idempotency
                BEGIN
                    INSERT INTO disk_pressure (payload) VALUES (zeroblob(1048576));
                END
                """
            )

    @staticmethod
    def _install_terminal_event_full_disk_trigger(app_home: Path) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            connection.execute("CREATE TABLE disk_pressure (payload BLOB NOT NULL)")
            connection.execute(
                f"""
                CREATE TRIGGER terminal_event_disk_full
                BEFORE INSERT ON events
                WHEN NEW.event_type = '{COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE}'
                BEGIN
                    INSERT INTO disk_pressure (payload) VALUES (zeroblob(1048576));
                END
                """
            )

    @staticmethod
    def _events(app_home: Path):
        with closing(connect_existing_database(database_path(app_home))) as connection:
            return SQLiteEventStore(connection).list_events()

    @contextmanager
    def _require_full_at(self, store_type, method):
        original = getattr(store_type, method)
        errors = []

        def observe(*args, **kwargs):
            try:
                return original(*args, **kwargs)
            except sqlite3.Error as error:
                errors.append(error.sqlite_errorcode)
                raise

        with patch.object(store_type, method, observe):
            yield
        self.assertEqual(errors, [sqlite3.SQLITE_FULL])

    @contextmanager
    def _limit_new_writers(self, *, additional_pages: int):
        def limited_connection(path, **options):
            connection = connect_existing_database(path, **options)
            try:
                # Set the real limit before application transaction guards acquire the connection.
                current = connection.execute("PRAGMA page_count").fetchone()[0]
                limit = current + additional_pages
                accepted = connection.execute(f"PRAGMA max_page_count = {limit}").fetchone()[0]
                self.assertEqual(accepted, limit)
            except BaseException:
                connection.close()
                raise
            return connection

        with patch.object(sqlite_database, "connect_existing_database", limited_connection):
            yield


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_real_gate_call_to_store_base_exception_releases_exact_handoff(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        real_gates = ComputerExecutionProcessGates()
        raising_gates = _RaiseAfterPhysicalAcquire(real_gates)

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=raising_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        real_gates.begin_shutdown()
        shutdown = real_gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            shutdown.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(shutdown.active_physical_leases, 0)
        self.assertEqual(shutdown.newly_quarantined_physical_resources, 0)
        self.assertNotIn("catalog.prepare", harness.events)

    def test_real_gate_foreign_thread_retained_custody_drains_during_shutdown(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")
        real_gates = ComputerExecutionProcessGates()
        service = harness.service(process_gates=real_gates)
        results: list[Any] = []
        failures: list[BaseException] = []

        def execute_on_worker() -> None:
            try:
                results.append(service.execute_supervised(fixture.command))
            except BaseException as error:
                failures.append(error)

        with harness.installed(fake_physical_handoff=False):
            worker = threading.Thread(target=execute_on_worker)
            worker.start()
            worker.join(timeout=2.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        self.assertIs(
            results[0].state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        retain_calls_before_zero = harness.events.count("catalog.retain_quarantine")
        started = time.monotonic()
        incomplete = service.finish_shutdown(timeout_seconds=0.0)
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1)
        self.assertEqual(
            harness.events.count("catalog.retain_quarantine"),
            retain_calls_before_zero,
        )
        self.assertIs(
            incomplete.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(incomplete.active_physical_leases, 1)

        harness.catalog.retain_error = None
        completed = service.finish_shutdown(timeout_seconds=1.0)

        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed.active_physical_leases, 0)
        self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_worker_pre_t1_handoff_failures_remain_safely_drained(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        for failure_kind in ("one_shot", "persistent"):
            with self.subTest(failure_kind=failure_kind):
                harness = _Harness(fixture)
                harness.t1_result = SimpleNamespace(
                    state=ComputerExecutionT1PersistenceState.EXPIRED,
                    receipt=None,
                    idempotency_record=None,
                )
                if failure_kind == "one_shot":
                    harness.handoff.close_errors = [
                        RuntimeError("one-shot supervisor close failure")
                    ]
                else:
                    harness.handoff.close_error = RuntimeError(
                        "persistent supervisor close failure"
                    )
                real_gates = ComputerExecutionProcessGates()
                service = harness.service(process_gates=real_gates)
                results: list[Any] = []
                failures: list[BaseException] = []

                def execute_on_worker(
                    execution_service: commands.DirectSupervisedComputerExecutionService,
                    result_sink: list[Any],
                    failure_sink: list[BaseException],
                ) -> None:
                    try:
                        result_sink.append(execution_service.execute_supervised(fixture.command))
                    except BaseException as error:
                        failure_sink.append(error)

                with harness.installed(fake_physical_handoff=False):
                    worker = threading.Thread(
                        target=execute_on_worker,
                        args=(service, results, failures),
                    )
                    worker.start()
                    worker.join(timeout=2.0)

                self.assertFalse(worker.is_alive())
                self.assertEqual(failures, [])
                self.assertEqual(len(results), 1)
                self.assertIs(
                    results[0].state,
                    ComputerExecutionDirectResultState.UNAVAILABLE,
                )
                if failure_kind == "one_shot":
                    self.assertEqual(service._unfenced_custodies, [])
                    completed = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                else:
                    self.assertEqual(len(service._unfenced_custodies), 1)
                    incomplete = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        incomplete.state,
                        ComputerExecutionProcessGateShutdownState.INCOMPLETE,
                    )
                    self.assertEqual(incomplete.active_physical_leases, 1)
                    harness.handoff.close_error = None
                    completed = service.finish_shutdown(timeout_seconds=1.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                    self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_t1_base_exception_quarantines_without_callback(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.persist_t1_error = KeyboardInterrupt()
        real_gates = ComputerExecutionProcessGates()

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=real_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        self.assertEqual(harness.handoff.invoke_count, 0)
        self.assertEqual(harness.persist_t2_calls, 0)
        self.assertEqual(
            real_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        completed = service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

    def test_real_gate_t2_interruptions_never_disclose_transient_response(self) -> None:
        fixture = _fixture(origin="local.cli")

        confirm_harness = _Harness(fixture)
        confirm_harness.confirm_t2_error = RuntimeError("T2 confirmation interrupted")
        confirm_gates = ComputerExecutionProcessGates()
        with confirm_harness.installed(fake_physical_handoff=False):
            confirm_service = confirm_harness.service(process_gates=confirm_gates)
            confirm_result = confirm_service.execute_supervised(fixture.command)

        self.assertIs(
            confirm_result.state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(confirm_result.provider_response)
        self.assertEqual(
            confirm_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        self.assertIs(
            confirm_service.finish_shutdown(timeout_seconds=0.0).state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

        close_harness = _Harness(fixture)
        close_gates = ComputerExecutionProcessGates()

        def interrupted_close(_handoff: PhysicalResourceGateOperationHandoff) -> None:
            raise RuntimeError("confirmed T2 release interrupted")

        with (
            close_harness.installed(fake_physical_handoff=False),
            patch.object(
                PhysicalResourceGateOperationHandoff,
                "close_after_confirmed_t2",
                interrupted_close,
            ),
        ):
            close_service = close_harness.service(process_gates=close_gates)
            close_result = close_service.execute_supervised(fixture.command)

        self.assertIs(
            close_result.state,
            ComputerExecutionDirectResultState.UNAVAILABLE,
        )
        self.assertEqual(close_result.reason_code, "release_unavailable")
        self.assertIsNone(close_result.provider_response)
        self.assertIsNone(
            close_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            )
        )
        self.assertEqual(len(close_service._unfenced_custodies), 1)
        completed = close_service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(close_service._unfenced_custodies, [])

    def test_real_gate_failure_results_do_not_leak_sensitive_transient_values(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        secret_exception = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )
        for phase in ("t1", "provider", "t2"):
            with self.subTest(phase=phase):
                harness = _Harness(fixture)
                if phase == "t1":
                    harness.persist_t1_error = secret_exception
                elif phase == "provider":
                    harness.handoff.invoke_error = secret_exception
                else:
                    harness.persist_t2_error = secret_exception
                real_gates = ComputerExecutionProcessGates()
                with harness.installed(fake_physical_handoff=False):
                    service = harness.service(process_gates=real_gates)
                    result = service.execute_supervised(fixture.command)

                rendered = repr(result) + str(result.to_payload())
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(result.provider_response)
                for marker in (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                ):
                    self.assertNotIn(marker, rendered)
                    self.assertNotIn(marker, " ".join(harness.events))
                self.assertIs(
                    service.finish_shutdown(timeout_seconds=0.0).state,
                    ComputerExecutionProcessGateShutdownState.COMPLETE,
                )

    def test_failure_metadata_never_echoes_token_request_output_or_exception(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )

        result = harness.execute()
        rendered = repr(result) + str(result.to_payload())

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        for marker in (
            PROVIDER_EXCEPTION_MARKER,
            fixture.token.to_transport_value(),
            REQUEST_PATH_MARKER,
            OUTPUT_MARKER.decode("ascii"),
        ):
            self.assertNotIn(marker, rendered)
            self.assertNotIn(marker, " ".join(harness.events))
        assert harness.last_persist_t1 is not None
        self.assertNotIn("request", harness.last_persist_t1)
        self.assertIsNone(harness.last_persist_t2)

    def test_shutdown_methods_delegate_to_the_process_gate_manager(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        service = harness.service()

        service.begin_shutdown()
        result = service.finish_shutdown(timeout_seconds=1.0)

        self.assertEqual(result, harness.gates.shutdown_result)
        self.assertEqual(
            harness.events,
            [
                "gates.begin_shutdown",
                "gates.begin_shutdown",
                "gates.finish_shutdown",
            ],
        )

    def test_monotonic_clock_has_the_host_default_when_not_injected(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)

        service = commands.DirectSupervisedComputerExecutionService(
            storage_provider=SQLiteConversationStorageProvider(
                database_path(Path("/tmp/brane-direct-service-default-clock"))
            ),
            app_home=Path("/tmp/brane-direct-service-default-clock"),
            catalog=harness.catalog,
            process_gates=harness.gates,
        )

        self.assertIs(service._monotonic_ns, commands.time.monotonic_ns)


if __name__ == "__main__":
    unittest.main()
