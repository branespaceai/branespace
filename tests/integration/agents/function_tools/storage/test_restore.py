"""Populated journal metadata survives native restore without renewed custody."""

import unittest
from dataclasses import replace

from psycopg import Error

from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture
from tests.integration.substrate.restore.native import fixture, test_native_tools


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
