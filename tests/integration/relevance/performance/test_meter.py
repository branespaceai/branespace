"""Tests that challenge observation coverage, cleanup, and content minimization."""

import json
import sqlite3
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from unittest.mock import patch

from .meter import InstrumentationError, SQLiteMeter


class SQLiteMeterTests(unittest.TestCase):
    def test_lease_facade_preserves_repository_read_attribution(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.sqlite.relevance.projections.message_source import (
            SQLiteMessageRelevanceSource,
        )

        @contextmanager
        def open_connection(_profile, _binding):
            with closing(sqlite3.connect(":memory:", isolation_level=None)) as native:
                native.row_factory = sqlite3.Row
                native.execute(
                    "CREATE TABLE conversation_relevance_state "
                    "(singleton INTEGER, eligible_count INTEGER, projection_revision INTEGER)"
                )
                native.execute("INSERT INTO conversation_relevance_state VALUES (1, 0, 0)")
                native.execute(
                    "CREATE TABLE conversation_relevance_changes "
                    "(corpus_revision INTEGER, source_event_sequence INTEGER)"
                )
                yield native

        owner = ConnectionOwner(binding=lambda: None, opener=open_connection)
        meter = SQLiteMeter()
        with meter.enabled():
            try:
                with owner.lease("read", readonly=True) as lease:
                    connection = LeaseConnection(lease)
                    with meter.measure("repository"):
                        self.assertEqual(SQLiteMessageRelevanceSource(connection).count(), 0)
                    connection.retire()
                    lease.mark_reusable()
            finally:
                owner.close()
        report = meter.report()
        self.assertTrue(report["valid"])
        window = report["windows"][0]
        self.assertEqual(window["statements"], {"SELECT": 1})
        self.assertEqual(len(window["read_sites"]), 1)
        self.assertTrue(
            next(iter(window["read_sites"])).startswith(
                "branespace/data_layer/sqlite/relevance/projections/message_source.py:_read_facts:"
            )
        )

    def test_retained_connections_are_observed_across_independent_windows(self):
        meter = SQLiteMeter()
        with meter.enabled():
            with meter.measure("setup"):
                before = sqlite3.connect(":memory:")
            try:
                with meter.measure("first"):
                    retained = sqlite3.dbapi2.connect(":memory:")
                    before.execute("SELECT 1").fetchone()
                    retained.execute("SELECT 2").fetchone()
                with meter.measure("second"):
                    before.execute("SELECT 3").fetchone()
                    retained.execute("SELECT 4").fetchone()
            finally:
                with meter.measure("cleanup"):
                    before.close()
                    retained.close()
        setup, first, second, cleanup = meter.report()["windows"]
        self.assertEqual(setup["connections_opened"], 1)
        self.assertEqual(first["statements"], {"SELECT": 2})
        self.assertEqual(second["statements"], {"SELECT": 2})
        self.assertEqual((first["connections_opened"], second["connections_opened"]), (1, 0))
        self.assertEqual(
            (first["connections_live_at_start"], first["connections_live_peak"]), (1, 2)
        )
        self.assertEqual(cleanup["connections_closed"], 2)
        self.assertEqual(meter.report()["lifecycle"]["live"], 0)
        self.assertTrue(meter.report()["valid"])

    def test_failed_action_is_recorded_without_its_message_or_sql_values(self):
        meter = SQLiteMeter()
        secret = "never-persist-this-private-parameter"
        with (
            meter.enabled(),
            self.assertRaisesRegex(RuntimeError, secret),
            meter.measure("failed"),
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            connection.execute("-- private SQL comment\nSELECT ?", (secret,)).fetchone()
            raise RuntimeError(secret)
        report = meter.report()
        window = report["windows"][0]
        self.assertEqual(window["error_type"], "RuntimeError")
        self.assertEqual(window["statements"], {"SELECT": 1})
        self.assertEqual((window["connections_opened"], window["connections_closed"]), (1, 1))
        self.assertNotIn(secret, json.dumps(report))
        self.assertNotIn("private SQL comment", json.dumps(report))
        self.assertNotIn(":memory:", json.dumps(report))
        self.assertTrue(report["valid"], "An operation failure does not invalidate observation")

    def test_close_failure_is_not_reported_as_a_closed_connection(self):
        meter = SQLiteMeter()
        with meter.enabled():
            connection = sqlite3.connect(":memory:")
            self.assertIs(type(connection), sqlite3.Connection)
            with (
                self.assertRaises(sqlite3.ProgrammingError),
                meter.measure("failed_close"),
                ThreadPoolExecutor(max_workers=1) as worker,
            ):
                worker.submit(connection.close).result()
            with meter.measure("cleanup"):
                connection.close()
                connection.close()  # SQLite's idempotent close is not another physical close.
        failed, cleanup = meter.report()["windows"]
        self.assertEqual(failed["connections_close_failures"], 1)
        self.assertEqual(failed["connections_closed"], 0)
        self.assertEqual(failed["connections_live_at_end"], 1)
        self.assertEqual(cleanup["connections_closed"], 1)
        self.assertEqual(meter.report()["lifecycle"]["live"], 0)

    def test_retained_handle_is_disarmed_and_remains_usable_after_meter_exit(self):
        native = sqlite3.connect
        meter = SQLiteMeter()
        with meter.enabled(), meter.measure("read"):
            connection = sqlite3.connect(":memory:")
            connection.execute("SELECT 1").fetchone()
        before = meter.report()
        try:
            self.assertIs(sqlite3.connect, native)
            self.assertIsNone(sys.getprofile())
            self.assertFalse(meter._connections)
            self.assertEqual(connection.execute("SELECT 2").fetchone(), (2,))
            self.assertEqual(meter.report(), before)
        finally:
            connection.close()

    def test_trace_failure_is_latched_even_though_sqlite_swallows_callback_exceptions(self):
        meter = SQLiteMeter()
        with (
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            meter.measure("trace_failure"),
            closing(sqlite3.connect(":memory:")) as connection,
            patch.object(meter, "_record_statement", side_effect=RuntimeError("secret")),
        ):
            self.assertEqual(connection.execute("SELECT 1").fetchone(), (1,))
        self.assertFalse(meter.report()["valid"])
        self.assertEqual(meter.report()["observer_errors"], {"trace_callback_failed": 1})
        self.assertNotIn("secret", json.dumps(meter.report()))
        self.assertEqual(meter.report()["lifecycle"]["live"], 0)

    def test_progress_failure_is_latched_and_does_not_replace_an_operation_failure(self):
        meter = SQLiteMeter(progress_interval=1)
        error = RuntimeError("private operation failure")
        with (
            self.assertRaises(RuntimeError) as raised,
            meter.enabled(),
            meter.measure("progress_failure"),
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            with patch.object(meter, "_record_progress", side_effect=ValueError("secret")):
                connection.execute("SELECT 1").fetchone()
            raise error
        self.assertIs(raised.exception, error)
        self.assertFalse(meter.report()["valid"])
        self.assertGreater(meter.report()["observer_errors"]["progress_callback_failed"], 0)
        self.assertEqual(meter.report()["windows"][0]["error_type"], "RuntimeError")

    def test_callback_replacement_cannot_silently_disable_measurement(self):
        meter = SQLiteMeter()
        with (
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            meter.measure("replacement"),
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            connection.set_trace_callback(None)
            connection.execute("SELECT 1").fetchone()
        self.assertEqual(meter.report()["observer_errors"], {"trace_callback_replaced": 1})

    def test_vm_work_and_times_are_observed_without_fabricated_rows_or_bytes(self):
        meter = SQLiteMeter(progress_interval=100)
        with (
            meter.enabled(),
            meter.measure("work"),
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            total = connection.execute(
                "WITH RECURSIVE n(v) AS (VALUES(1) UNION ALL SELECT v+1 FROM n WHERE v<1000) "
                "SELECT sum(v) FROM n"
            ).fetchone()[0]
        report, window = meter.report(), meter.report()["windows"][0]
        self.assertEqual(total, 500500)
        self.assertEqual(window["statements"], {"WITH": 1})
        self.assertGreater(window["vm_progress_callbacks"], 0)
        self.assertEqual(window["vm_steps_approx"], window["vm_progress_callbacks"] * 100)
        self.assertGreater(window["elapsed_seconds"], 0)
        self.assertGreaterEqual(window["process_cpu_seconds"], 0)
        self.assertIn("bytes_read", report["unavailable_metrics"])
        self.assertNotIn("bytes_read", window)

    def test_disarm_failure_is_reported_and_hooks_are_inert(self):
        meter = SQLiteMeter()
        with (
            self.assertRaises(InstrumentationError),
            patch.object(meter, "_detach_callbacks", side_effect=OSError("private")),
            meter.enabled(),
            meter.measure("disarm_failure"),
        ):
            connection = sqlite3.connect(":memory:")
        self.assertEqual(meter.report()["observer_errors"], {"observer_disarm_failed": 1})
        try:
            before = meter.report()
            connection.execute("SELECT 1").fetchone()
            self.assertEqual(meter.report(), before)
        finally:
            connection.set_trace_callback(None)
            connection.set_progress_handler(None, 0)
            connection.close()

    def test_native_profile_failure_is_latched_without_disabling_it(self):
        meter = SQLiteMeter()
        with (
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            meter.measure("profile_failure"),
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            with patch.object(meter, "_record_native", side_effect=ValueError("private")):
                connection.execute("SELECT 1").fetchone()
            self.assertIs(sys.getprofile(), meter._profile_callback)
        self.assertGreater(meter.report()["observer_errors"]["native_profile_failed"], 0)
        self.assertEqual(meter.report()["lifecycle"]["live"], 0)

    def test_rejects_nested_meters_and_custom_factories(self):
        meter = SQLiteMeter()
        with meter.enabled(), self.assertRaises(InstrumentationError), SQLiteMeter().enabled():
            self.fail("Nested meter admitted")
        with (
            self.assertRaises(InstrumentationError),
            SQLiteMeter().enabled() as custom,
            custom.measure("custom_factory"),
        ):
            sqlite3.connect(":memory:", factory=lambda *args, **kwargs: None)
        self.assertFalse(custom.report()["valid"])

    def test_failed_open_counts_attempt_without_a_successful_connection(self):
        meter = SQLiteMeter()
        with (
            meter.enabled(),
            self.assertRaises(sqlite3.OperationalError),
            meter.measure("failed_open"),
        ):
            sqlite3.connect("file:/nonexistent/disposable-parent/db?mode=ro", uri=True)
        window = meter.report()["windows"][0]
        self.assertEqual(window["connections_open_attempts"], 1)
        self.assertEqual(window["connections_open_failures"], 1)
        self.assertEqual(window["connections_opened"], 0)
        self.assertEqual(meter.report()["lifecycle"]["live"], 0)

    def test_native_profile_replacement_invalidates_counts(self):
        meter = SQLiteMeter()
        with self.assertRaises(InstrumentationError), meter.enabled(), meter.measure("lost_hook"):
            sys.setprofile(None)
        self.assertFalse(meter.report()["valid"])
        self.assertGreater(meter.report()["observer_errors"]["native_profile_lost"], 0)

    def test_preexisting_connection_cannot_produce_a_valid_zero_measurement(self):
        meter = SQLiteMeter()
        with (
            closing(sqlite3.connect(":memory:")) as connection,
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            meter.measure("read"),
        ):
            connection.cursor().execute("SELECT 1").fetchone()
        report = meter.report()
        self.assertFalse(report["valid"])
        self.assertGreater(report["observer_errors"]["unobserved_connection_used"], 0)
        self.assertEqual(report["lifecycle"]["opened"], 0)

    def test_prebound_native_connect_alias_cannot_hide_an_open_and_close(self):
        connect_alias = sqlite3.connect
        meter = SQLiteMeter()
        with (
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            meter.measure("alias"),
            closing(connect_alias(":memory:")) as connection,
        ):
            connection.execute("SELECT 1").fetchone()
        report = meter.report()
        self.assertFalse(report["valid"])
        self.assertGreater(report["observer_errors"]["unobserved_connection_used"], 0)
        self.assertEqual(report["lifecycle"]["opened"], 0)

    def test_prebound_native_alias_open_without_use_is_still_invalid(self):
        connect_alias = sqlite3.connect
        meter = SQLiteMeter()
        try:
            with self.assertRaises(InstrumentationError), meter.enabled(), meter.measure("alias"):
                connection = connect_alias(":memory:")
            self.assertEqual(meter.report()["observer_errors"], {"unobserved_connect_entry": 1})
            self.assertFalse(meter.report()["valid"])
        finally:
            connection.close()
