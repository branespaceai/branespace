"""Actual same-deployment restore cannot revive retained consumption authority."""

from dataclasses import replace

from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from tests.integration.agents.runs.sequential.storage.test_initialization import (
    SelectedInitializationContract,
)
from tests.integration.substrate.restore.native import fixture, test_native_tools


class PostgreSQLInitializationRestoreTests(fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_restored_approval_cannot_use_departed_history_authority(self):
        history, namespace, departed, path, tools = self.prepare()
        selected = [self.provider(history, operator=True)]

        class CurrentProvider:
            def phase_session(self, **values):
                return selected[0].phase_session(**values)

            def session(self, *, readonly=False):
                return selected[0].session(readonly=readonly)

        # Use real canonical fixture authority and the production initializer;
        # this never loads a plugin or launches external work during maintenance.
        proof = SelectedInitializationContract()
        proof.home = path.parent
        proof.provider = CurrentProvider()
        proof.enterContext = self.enterContext
        proof.assertEqual = self.assertEqual
        proof.assertTrue = self.assertTrue
        proof.arrange()
        sealed = proof.seal()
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
        # Even a newly admitted connection cannot upgrade the old in-memory seal.
        selected[0] = self.provider(current)
        result = proof.consume(sealed)
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(result.custody)
        with selected[0].session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.history.current(), current)
            self.assertEqual(reader.runtime.list_jobs(), ())
            self.assertEqual(
                reader.sequential_challenges.get(proof.challenge.challenge_id), proof.approved
            )
