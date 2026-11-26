"""Complete journal sets and native restore retain strict canonical readback."""

import os
import unittest
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import Error

from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import fixture, test_native_tools
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class InvocationSetContract(SelectedJournalFixture):
    def complete_invocations(self):
        self.arrange()
        records = []
        for index in range(3):
            if index:
                self.next_proposal()
            seal = self.reserve()
            self.journal.mark_dispatch_started(seal)
            records.append(
                self.journal.settle(
                    seal,
                    observation=self.observation(success=True),
                    result_bytes=19,
                )
            )
        return tuple(records)

    def test_single_invocation_set_reads_each_lifecycle_state(self):
        self.arrange()
        seal = self.reserve()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        for state in ("reserved", "dispatched", "settled"):
            if state == "dispatched":
                self.journal.mark_dispatch_started(seal)
            if state == "settled":
                expected = self.journal.settle(
                    seal,
                    observation=self.observation(success=True),
                    result_bytes=19,
                )
            else:
                expected = self.journal.inspect(seal)
            identity = expected.reservation.payload["invocation_id"]
            with (
                self.subTest(state=state),
                self.run_storage.read("fixture.singleton." + state) as phase,
            ):
                store = phase.session.tool_invocations
                self.assertEqual(store.get(identity), expected)
                with meter.enabled(), meter.measure(state + ".set"):
                    self.assertEqual(store.get_many((identity,)), (expected,))
                with meter.enabled(), meter.measure(state + ".run"):
                    self.assertEqual(store.list_for_run(self.parents["run_id"]), (expected,))
            for operation in ("set", "run"):
                calls = [
                    call
                    for call in meter.calls
                    if call["window"] == state + "." + operation
                    and call["method"] == "execute"
                    and not call["driver_internal"]
                    and any("tool_invocations/readback_set.py:" in site for site in call["sites"])
                ]
                self.assertEqual(len(calls), 1)
        self.assertTrue(meter.report()["valid"])

    def test_complete_invocation_set_preserves_order_holes_and_one_acquisition(self):
        expected = self.complete_invocations()
        ids = tuple(record.reservation.payload["invocation_id"] for record in expected)
        selectors = (ids[2], str(uuid4()), ids[0], ids[2], ids[1])
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.run_storage.read("fixture.invocation_set") as phase:
            store = phase.session.tool_invocations
            scalar = tuple(store.get(identity) for identity in selectors)
            with meter.enabled(), meter.measure("set"):
                actual = store.get_many(selectors)
            self.assertEqual(actual, scalar)
            self.assertEqual(actual, (expected[2], None, expected[0], expected[2], expected[1]))
            self.assertIsNot(actual[0], actual[3])
            with meter.enabled(), meter.measure("run"):
                self.assertEqual(store.list_for_run(self.parents["run_id"]), expected)
            self.assertEqual(store.get_many(()), ())
        self.assertTrue(meter.report()["valid"])
        # Count real native execution under the shared set owner; boundary and
        # driver-internal guards remain visible without replacing reader pins.
        for window in ("set", "run"):
            calls = [
                call
                for call in meter.calls
                if call["window"] == window
                and call["method"] == "execute"
                and not call["driver_internal"]
                and any("tool_invocations/readback_set.py:" in site for site in call["sites"])
            ]
            self.assertEqual(len(calls), 1)

    def test_invocation_set_next_phase_rejects_duplicate_terminal_fact(self):
        expected = self.complete_invocations()
        ids = tuple(record.reservation.payload["invocation_id"] for record in expected)
        with self.run_storage.read("fixture.invocation_set.before") as phase:
            self.assertEqual(phase.session.tool_invocations.get_many(ids), expected)
        with (
            self.reopen().session() as writer,
            writer.transaction(),
            patch.object(
                import_module(type(writer.events).__module__),
                "project_resource_event",
                return_value=None,
            ),
        ):
            event = writer.events.get_event(expected[1].settlement_event_id)
            writer.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        for method, argument in (("get_many", ids), ("list_for_run", self.parents["run_id"])):
            with (
                self.subTest(method=method),
                self.run_storage.read("fixture.invocation_set.after") as phase,
                self.assertRaises(ToolInvocationPersistenceError),
            ):
                getattr(phase.session.tool_invocations, method)(argument)

    def test_invocation_set_substituted_reader_keeps_scalar_fallback(self):
        expected = self.complete_invocations()
        ids = tuple(record.reservation.payload["invocation_id"] for record in expected)
        with self.run_storage.read("fixture.invocation_set.substitution") as phase:
            store = phase.session.tool_invocations
            original, calls = type(store)._read, []

            def changed(owner, identity, **options):
                calls.append((identity, options))
                return original(owner, identity, **options)

            with patch.object(type(store), "_read", changed):
                self.assertEqual(store.get_many(ids), expected)
            self.assertEqual(calls, [(identity, {}) for identity in ids])

    def test_invocation_set_rejects_relation_pointing_at_another_move(self):
        expected = self.complete_invocations()
        ids = tuple(record.reservation.payload["invocation_id"] for record in expected)
        with self.reopen().session() as writer, writer.transaction():
            dialect = type(writer.tool_invocations).__module__.split(".")[2]
            bind = (
                (lambda name: ":" + name)
                if dialect in ("sqlite", "oracle")
                else lambda name: f"%({name})s"
            )
            table = (
                "[__core__].[relation_participants]"
                if dialect == "sqlserver"
                else "relation_participants"
            )
            statement = (
                f"UPDATE {table} SET target_id={bind('target')} "
                f"WHERE relation_id={bind('relation')} AND role='tool_move'"
            )
            values = {"target": expected[2].move.id, "relation": ids[0]}
            if dialect in ("sqlite", "postgresql"):
                writer._connection.execute(statement, values).close()
            else:
                import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
                    writer._connection,
                    statement,
                    values,
                )
        for method, argument in (("get", ids[0]), ("get_many", ids)):
            with (
                self.subTest(method=method),
                self.run_storage.read("fixture.invocation_set.foreign_move") as phase,
                self.assertRaises(ToolInvocationPersistenceError),
            ):
                getattr(phase.session.tool_invocations, method)(argument)

    def test_invocation_set_inventory_keeps_foreign_source_events(self):
        expected = self.complete_invocations()
        ids = tuple(record.reservation.payload["invocation_id"] for record in expected)
        with (
            self.reopen().session() as writer,
            writer.transaction(),
            patch.object(
                import_module(type(writer.events).__module__),
                "project_resource_event",
                return_value=None,
            ),
        ):
            event = writer.events.get_event(expected[1].settlement_event_id)
            writer.events.append(
                event_type=event.event_type,
                source="fixture.other.operation",
                actor_id=event.actor_id,
                payload=event.payload,
            )
        with self.run_storage.read("fixture.invocation_set.foreign_source") as phase:
            self.assertEqual(phase.session.tool_invocations.get_many(ids), expected)
            with self.assertRaises(ToolInvocationPersistenceError):
                phase.session.tool_invocations.list_for_run(self.parents["run_id"])


class SQLiteInvocationSetTests(InvocationSetContract, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInvocationSetTests(InvocationSetContract, unittest.TestCase):
    setUp = journal_fixture.PostgreSQLJournalTests.setUp
    reopen = journal_fixture.PostgreSQLJournalTests.reopen


class _NativeInvocationSetFixture:
    def setUp(self):
        self.native_fixture = self.fixture_type()
        self.addCleanup(self.native_fixture.doCleanups)
        self.native_fixture.setUp()
        self.provider = self.reopen()

    def reopen(self):
        return self.native_fixture.provider()


class OracleInvocationSetTests(
    _NativeInvocationSetFixture, InvocationSetContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class MySQLInvocationSetTests(
    _NativeInvocationSetFixture, InvocationSetContract, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class SQLServerInvocationSetTests(
    _NativeInvocationSetFixture, InvocationSetContract, SQLServerRestoreFixture
):
    fixture_type = SQLServerRestoreFixture


class PostgreSQLJournalRestoreTests(fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_populated_journal_roundtrip_does_not_renew_old_history_authority(self):
        history, namespace, departed, path, tools = self.prepare()

        class JournalFixture(SelectedJournalFixture, unittest.TestCase):
            def reopen(self):
                return self.provider

        journal = JournalFixture()
        journal.provider = self.provider(history, operator=True)
        journal.database_error = Error
        try:
            journal.arrange()
            seal = journal.reserve()
            journal.journal.mark_dispatch_started(seal)
            settled = journal.journal.settle(
                seal, observation=journal.observation(success=True), result_bytes=19
            )
            with journal.storage.transaction() as scope:
                journal.runtime.transition_run_in_current_transaction(
                    scope=scope,
                    run_id=journal.parents["run_id"],
                    state=RunState.COMPLETED,
                    actor_id="local.node.operator",
                )
                journal.runtime.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=journal.parents["job_id"],
                    state=JobState.COMPLETED,
                    actor_id="local.node.operator",
                )
            approval = journal.store.get_by_id(journal.prepared.payload["approval_id"])
            invocation_id = settled.reservation.payload["invocation_id"]
        finally:
            journal.doCleanups()
        artifact = self.export(history, namespace, departed, path, tools)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as reader:
            with reader.read_snapshot():
                self.assertEqual(reader.tool_invocations.get(invocation_id), settled)
                self.assertEqual(
                    reader.tool_approvals.get_by_id(approval.payload["approval_id"]), approval
                )
                self.assertEqual(
                    reader.runtime.get_run(journal.parents["run_id"]).state, RunState.COMPLETED
                )
                self.assertEqual(
                    reader.runtime.get_job(journal.parents["job_id"]).state, JobState.COMPLETED
                )
                self.assertEqual(
                    len(reader.runtime.list_moves_for_run(journal.parents["run_id"])), 2
                )
            journal.storage = reader
            with self.assertRaises(CoreStorageUnavailable):
                journal.new_journal()
