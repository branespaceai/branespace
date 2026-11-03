"""Native profiling checks using real CPython sqlite3 C calls, without SQL Server."""

import json
import sqlite3
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from .native_meter import NativeMeasurementError, NativeMeter, _sqlserver_plan_nodes


def driver():
    return SimpleNamespace(
        connect=sqlite3.connect,
        Connection=sqlite3.Connection,
        Cursor=sqlite3.Cursor,
        pooling=False,
    )


class NativeMeterTests(unittest.TestCase):
    def test_sqlserver_plan_keeps_only_operator_metadata_and_direct_counters(self):
        xml = """<ShowPlanXML xmlns="urn:fixture"><StmtSimple StatementText="private SQL">
          <RelOp PhysicalOp="Index Seek"><RunTimeInformation>
            <RunTimeCountersPerThread ActualRows="1" ActualRowsRead="2" />
            <RunTimeCountersPerThread ActualRows="3" ActualRowsRead="4" />
          </RunTimeInformation><IndexScan>
            <Object Database="private destination" Schema="private schema"
              Table="[scoped_grant_fact_state]" Index="[fixed_index]" />
            <RelOp PhysicalOp="Index Scan"><RunTimeInformation>
              <RunTimeCountersPerThread ActualRows="100" />
            </RunTimeInformation><IndexScan><Object Table="[events]" /></IndexScan></RelOp>
          </IndexScan><ParameterList>private binding</ParameterList></RelOp>
          <RelOp PhysicalOp="Table Scan"><RunTimeInformation>
            <RunTimeCountersPerThread ActualRows="1" ActualRowsRead="13" />
          </RunTimeInformation><TableScan>
            <Object Database="private destination" Schema="private schema"
              Table="[relevance_host_projection_coordination]" />
          </TableScan></RelOp>
        </StmtSimple></ShowPlanXML>"""
        nodes = _sqlserver_plan_nodes(xml)
        self.assertEqual(
            nodes,
            [
                {
                    "operation": "Index Seek",
                    "table": "[scoped_grant_fact_state]",
                    "index": "[fixed_index]",
                    "rows": 4,
                    "rows_read": 6,
                },
                {"operation": "Index Scan", "table": "[events]", "rows": 100},
                {
                    "operation": "Table Scan",
                    "table": "[relevance_host_projection_coordination]",
                    "rows": 1,
                    "rows_read": 13,
                },
            ],
        )
        self.assertNotIn("private", json.dumps(nodes))

    def test_retained_handles_stay_visible_across_windows_without_new_opens(self):
        native = driver()
        meter = NativeMeter(native)
        with meter.enabled():
            first = native.connect(":memory:")
            with meter.measure("warm.read"):
                first.execute("SELECT 1").close()
            with meter.measure("second.handle"):
                second = native.connect(":memory:")
            with meter.measure("cleanup"):
                first.close()
                second.close()
        report = meter.report()
        self.assertTrue(report["valid"], report)
        read, opened, cleanup = report["windows"]
        self.assertEqual(read["connections_opened"], 0)
        self.assertEqual(read["connections_live_at_start"], 1)
        self.assertEqual(read["driver_calls"]["Connection.execute"], 1)
        self.assertEqual(opened["connections_opened"], 1)
        self.assertEqual(opened["connections_closed"], 0)
        self.assertEqual(opened["connections_live_peak"], 2)
        self.assertEqual(cleanup["connections_opened"], 0)
        self.assertEqual(cleanup["connections_closed"], 2)
        self.assertEqual(report["lifecycle"]["connections_opened"], 2)
        self.assertEqual(report["lifecycle"]["connections_closed"], 2)
        self.assertEqual(report["lifecycle"]["connections_live"], 0)
        self.assertEqual(report["lifecycle"]["connections_live_peak"], 2)

    def test_driver_failure_is_not_counted_as_successful_open(self):
        native = driver()
        failure = OSError("sensitive connection destination")
        native.connect = lambda *_args, **_kwargs: (_ for _ in ()).throw(failure)
        meter = NativeMeter(native)
        with self.assertRaises(OSError) as raised, meter.enabled(), meter.measure("failed.open"):
            native.connect("credentials")
        self.assertIs(raised.exception, failure)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["lifecycle"]["connection_failures"], 1)
        self.assertEqual(report["lifecycle"].get("connections_opened", 0), 0)
        self.assertEqual(report["windows"][0]["error_type"], "OSError")
        self.assertNotIn("sensitive", json.dumps(report))
        self.assertNotIn("credentials", json.dumps(report))

    def test_failed_close_remains_live_and_preserves_the_driver_error(self):
        native = driver()
        meter = NativeMeter(native)
        # Manufacture a handle whose native close rejects this thread. The
        # measured API returns normally; close emits a real C-call exception.
        with ThreadPoolExecutor(max_workers=1) as worker:
            native.connect = lambda *args: worker.submit(sqlite3.connect, *args).result(timeout=2)
            try:
                with meter.enabled():
                    connection = native.connect(":memory:")
                    with (
                        meter.measure("close.failure"),
                        self.assertRaises(sqlite3.ProgrammingError),
                    ):
                        connection.close()
            finally:
                # Cleanup needs the native owner thread and is deliberately
                # outside this single-thread observer's claimed coverage.
                worker.submit(connection.close).result(timeout=2)
        self.assertEqual(meter.report()["lifecycle"]["connection_close_failures"], 1)
        self.assertEqual(meter.report()["lifecycle"].get("connections_closed", 0), 0)
        self.assertEqual(meter.report()["lifecycle"]["connections_live"], 1)

    def test_statement_categories_and_driver_calls_do_not_capture_private_values(self):
        native = driver()
        statements = SimpleNamespace(
            _execute=lambda _connection, cursor, statement, parameters: cursor.execute(
                statement, parameters
            )
        )
        meter = NativeMeter(native, statements_module=statements)
        with meter.enabled():
            connection = native.connect(":memory:")
            with meter.measure("private.read"):
                cursor = connection.cursor()
                statements._execute(
                    connection, cursor, "SELECT 'private SQL literal', ?", ("private binding",)
                )
                self.assertEqual(cursor.fetchone(), ("private SQL literal", "private binding"))
                cursor.close()
            connection.close()
        report = meter.report()
        self.assertEqual(report["windows"][0]["statements"], {"SELECT": 1})
        self.assertEqual(report["windows"][0]["driver_calls"]["Cursor.execute"], 1)
        serialized = json.dumps(report)
        self.assertNotIn("private SQL literal", serialized)
        self.assertNotIn("private binding", serialized)

    def test_observer_failure_is_latched_without_replacing_operation_failure(self):
        native = driver()
        meter = NativeMeter(native)
        operation_error = RuntimeError("private operation context")
        with (
            self.assertRaises(RuntimeError) as raised,
            meter.enabled(),
            patch.object(meter, "_opened", side_effect=ValueError("secret")),
            meter.measure("observer.failure"),
        ):
            connection = native.connect(":memory:")
            try:
                raise operation_error
            finally:
                connection.close()
        self.assertIs(raised.exception, operation_error)
        self.assertIn("measurement is incomplete", " ".join(operation_error.__notes__))
        report = meter.report()
        self.assertFalse(report["valid"])
        self.assertGreater(len(report["observer_errors"]), 0)
        self.assertNotIn("secret", json.dumps(report))
        self.assertNotIn("private operation context", json.dumps(report))
        self.assertIsNone(sys.getprofile())

    def test_observer_failure_fails_otherwise_successful_measurement(self):
        native = driver()
        meter = NativeMeter(native)
        with (
            self.assertRaises(NativeMeasurementError),
            meter.enabled(),
            patch.object(meter, "_statement", side_effect=ValueError),
        ):
            meter._observe("statement", lambda: meter._statement("secret"))
        self.assertFalse(meter.report()["valid"])

    def test_profile_observer_failure_is_latched_and_later_close_stays_observed(self):
        native = driver()
        meter = NativeMeter(native)
        observe = meter._profile_event

        def fail_execution(frame, event, function):
            if event == "c_call" and getattr(function, "__name__", None) == "execute":
                raise ValueError("private observer diagnostic")
            return observe(frame, event, function)

        with (
            self.assertRaises(NativeMeasurementError),
            meter.enabled(),
            patch.object(meter, "_profile_event", side_effect=fail_execution),
        ):
            connection = native.connect(":memory:")
            connection.execute("SELECT 1").close()
            connection.close()
        report = meter.report()
        self.assertFalse(report["valid"])
        self.assertEqual(report["lifecycle"]["connections_closed"], 1)
        self.assertNotIn("private observer diagnostic", json.dumps(report))

    def test_replacing_the_profile_hook_invalidates_the_measurement(self):
        meter = NativeMeter(driver())
        with self.assertRaises(NativeMeasurementError), meter.enabled():
            sys.setprofile(None)
        self.assertFalse(meter.report()["valid"])

    def test_failed_observer_setup_does_not_report_a_valid_empty_measurement(self):
        native = driver()
        original = native.connect
        meter = NativeMeter(native, statements_module=SimpleNamespace())
        with self.assertRaises(AttributeError), meter.enabled():
            self.fail("invalid observer setup was admitted")
        self.assertFalse(meter.report()["valid"])
        self.assertIs(native.connect, original)
        self.assertIsNone(sys.getprofile())

    def test_connection_created_before_enable_invalidates_coverage(self):
        native = driver()
        connection = native.connect(":memory:")
        meter = NativeMeter(native)
        with (
            self.assertRaises(NativeMeasurementError),
            meter.enabled(),
            meter.measure("unobserved"),
        ):
            connection.close()
        self.assertFalse(meter.report()["valid"])

    def test_cross_thread_open_is_explicitly_unverified(self):
        native = driver()
        meter = NativeMeter(native)

        def other_thread():
            connection = native.connect(":memory:")
            connection.close()

        with self.assertRaises(NativeMeasurementError), meter.enabled():
            worker = Thread(target=other_thread)
            worker.start()
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
        report = meter.report()
        self.assertFalse(report["valid"])
        self.assertIn(
            "foreign_thread_connect", {item["component"] for item in report["observer_errors"]}
        )

    def test_retained_handle_transferred_to_worker_invalidates_measurement_without_new_open(self):
        native = driver()
        meter = NativeMeter(native)
        values = []
        with self.assertRaises(NativeMeasurementError), meter.enabled():
            connection = native.connect(":memory:", check_same_thread=False)

            def other_thread():
                cursor = connection.execute("SELECT 7")
                values.append(cursor.fetchone()[0])
                cursor.close()
                connection.close()

            with meter.measure("retained.worker"):
                worker = Thread(target=other_thread)
                worker.start()
                worker.join(timeout=2)
                self.assertFalse(worker.is_alive())
        report = meter.report()
        self.assertEqual(values, [7])
        self.assertFalse(report["valid"])
        self.assertEqual(report["windows"][0]["connections_opened"], 0)
        self.assertEqual(report["windows"][0]["connections_closed"], 1)
        self.assertEqual(report["lifecycle"]["connections_live"], 0)
        self.assertIn(
            "foreign_thread_native_use", {item["component"] for item in report["observer_errors"]}
        )
        self.assertIsNone(threading.getprofile())
        self.assertIsNone(sys.getprofile())

    def test_preexisting_worker_with_unknown_profiler_is_not_modified(self):
        ready, finish = Event(), Event()
        retained = []

        def prior(*_):
            pass

        def existing_worker():
            sys.setprofile(prior)
            ready.set()
            finish.wait(timeout=2)
            retained.append(sys.getprofile())

        worker = Thread(target=existing_worker)
        worker.start()
        self.assertTrue(ready.wait(timeout=2))
        try:
            with self.assertRaises(NativeMeasurementError), NativeMeter(driver()).enabled():
                self.fail("preexisting peer thread was admitted")
        finally:
            finish.set()
            worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(retained, [prior])

    def test_default_thread_profiler_is_not_replaced(self):
        def prior(*_):
            pass

        threading.setprofile(prior)
        try:
            with self.assertRaises(NativeMeasurementError), NativeMeter(driver()).enabled():
                self.fail("default thread profiler was replaced")
            self.assertIs(threading.getprofile(), prior)
        finally:
            threading.setprofile(None)

    def test_enable_restores_connect_and_rejects_existing_profiler_or_pooling(self):
        native = driver()
        original = native.connect
        with NativeMeter(native).enabled():
            self.assertIsNot(native.connect, original)
        self.assertIs(native.connect, original)
        native.pooling = True
        with self.assertRaises(NativeMeasurementError), NativeMeter(native).enabled():
            self.fail("pooled driver was admitted")
        native.pooling = False

        def previous(*_):
            pass

        sys.setprofile(previous)
        try:
            with self.assertRaises(NativeMeasurementError), NativeMeter(native).enabled():
                self.fail("existing profiler was replaced")
            self.assertIs(sys.getprofile(), previous)
        finally:
            sys.setprofile(None)
