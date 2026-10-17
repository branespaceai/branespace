"""Actual Memory plugin + host Job runner + separate native Oracle maintenance."""

import os
import unittest
from unittest.mock import patch

from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from tests.integration.memory.revectorization_execution import (
    test_selected_actual_rebuild as selected,
)
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row
    from branespace.data_layer.oracle.memory.native_layout import layout_name
    from branespace.data_layer.oracle.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.models import native_vector_provisioning as steps


@unittest.skipUnless(ORACLE_AVAILABLE, "Oracle fixture not configured")
class OracleNativeActualRebuildTests(selected.OracleActualRebuildTests):
    @classmethod
    def setUpClass(cls):
        # Each real-plugin scenario owns a fresh schema, including settings.
        pass

    def setUp(self):
        if not os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE"):
            self.skipTest("Memory plugin source not configured")
        # Register schema cleanup after this test, once its runtime is closed.
        with patch.object(type(self), "addClassCleanup", self.addCleanup):
            OracleVectorFixture.setUpClass.__func__(type(self))
        super().setUp()
        revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.native = OracleMemoryNativeVectorLayoutProvisioner(
            type(self).owner, self.runtime, revision
        )

    def remount(self):
        super().remount()
        return _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=self.native,
        )

    def assert_native_count(self, job_id, expected):
        with open_connection(self.runtime) as connection:
            self.assertEqual(
                row(connection, f'SELECT COUNT(*) AS total FROM "{layout_name(job_id)}"')["total"],
                expected,
            )

    def test_native_preparation_precedes_real_handler_embedding_and_mirrors_all_batches(self):
        job_id = self.queue_http()
        driver = self.remount()
        original = self.native.prepare_rebuild_layout

        def prepare(request):
            self.assertEqual(self.model_calls(), 0)
            state, _ = self.corpus_state(job_id)
            self.assertEqual(state.state, "building")
            return original(request)

        with (
            self.target(),
            patch.object(self.native, "prepare_rebuild_layout", side_effect=prepare) as maintenance,
        ):
            result = driver.recover_startup()
        self.assertEqual(result.terminal_count, 1, result)
        maintenance.assert_called_once()
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)
        self.assert_native_count(job_id, 10)
        self.assertFalse(self.private_database.exists())

    def test_lost_ddl_ack_reacquires_and_reconciles_without_repeating_ddl(self):
        job_id = self.queue_http()
        driver = self.remount()
        statements, acquisitions = [], []
        original = self.native.prepare_rebuild_layout

        def prepare(request):
            self.assertEqual(self.model_calls(), 0)
            state, snapshot = self.corpus_state(job_id)
            self.assertEqual(state.state, "building")
            self.assertEqual(snapshot.generation, self.generation)
            acquisitions.append(request.acquisition_generation)
            return original(request)

        def lose(connection, statement):
            statements.append(statement)
            value = execute(connection, statement)
            if statement.startswith("CREATE TABLE"):
                raise TimeoutError("synthetic lost native acknowledgement")
            return value

        with (
            self.target(),
            patch.object(self.native, "prepare_rebuild_layout", side_effect=prepare),
            patch.object(steps, "execute", side_effect=lose),
        ):
            recovered = driver.recover_startup()
        self.assertEqual(recovered.terminal_count, 1, recovered)
        self.assertEqual(len(acquisitions), 2)
        self.assertGreater(acquisitions[1], acquisitions[0])
        self.assertEqual(sum(s.startswith("CREATE TABLE") for s in statements), 1)
        self.assertEqual(sum(s.startswith("GRANT ") for s in statements), 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)
        self.assert_native_count(job_id, 10)

    def test_unresolved_ddl_absence_blocks_embedding_and_is_never_replayed(self):
        job_id = self.queue_http()
        driver = self.remount()
        with (
            self.target(),
            patch.object(
                steps, "execute", side_effect=TimeoutError("synthetic unknown DDL")
            ) as ddl,
        ):
            for _ in range(2):
                recovered = driver.recover_startup()
                self.assertEqual(recovered.terminal_count, 0)
                self.assertEqual(recovered.outcome_unknown_count, 1)
                self.assertEqual(self.model_calls(), 0)
                state, snapshot = self.corpus_state(job_id)
                self.assertEqual(state.state, "building")
                self.assertEqual(snapshot.generation, self.generation)
            ddl.assert_called_once()
