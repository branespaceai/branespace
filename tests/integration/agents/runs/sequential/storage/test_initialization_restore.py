"""Actual same-deployment restore cannot revive retained consumption authority."""

from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from tests.integration.agents.runs.sequential.storage.test_initialization import (
    SelectedInitializationContract,
)
from tests.integration.substrate.restore.native import fixture, test_native_tools


class PostgreSQLInitializationRestoreTests(fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_restored_approval_cannot_use_departed_history_authority(self):
        archive = self.prepare()
        history, _, _, path, _ = archive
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
        current = test_native_tools.restore_export(self, archive, prepare_replacement)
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
