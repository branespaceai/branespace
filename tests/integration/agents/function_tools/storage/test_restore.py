"""Complete journal sets and native restore retain strict canonical readback."""

import os
import unittest
from unittest.mock import patch

from psycopg import Error

from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture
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
        archive = self.prepare()
        history, *_ = archive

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
        current = test_native_tools.restore_export(self, archive, prepare_replacement)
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
