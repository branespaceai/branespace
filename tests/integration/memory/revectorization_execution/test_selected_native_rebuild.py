"""Actual Memory plugin + host Job runner + separate native Oracle maintenance."""

import os
import unittest
from unittest.mock import patch

from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
)
from tests.integration.memory.revectorization_execution import (
    test_selected_actual_rebuild as selected,
)
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.agents.memory.native_indexes import inspect_index
    from branespace.data_layer.oracle.agents.memory.native_layout import layout_name
    from branespace.data_layer.oracle.agents.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row
    from branespace.data_layer.oracle.models import native_vector_indexes
    from branespace.data_layer.oracle.models import native_vector_provisioning as steps

from tests.integration.memory.revectorization_lifecycle import (
    test_http_memory_revectorizations as http,
)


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
        self.native = OracleMemoryNativeVectorLayoutProvisioner(
            type(self).owner,
            self.runtime,
            self.provider.expected_revision,
            expected_history=self.provider.expected_history,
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

    def assert_source_readable(self, snapshot):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            candidates = session.memory_corpus.read_page(
                owner=self.owner,
                generation_pin=self.generation.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="synthetic-unrelated-exclusion",
                limit=8,
            )
        self.assertEqual(len(candidates), 8)

    def test_native_preparation_precedes_real_handler_embedding_and_mirrors_all_batches(self):
        job_id = self.queue_http()
        driver = self.remount()
        original = self.native.prepare_rebuild_layout

        def prepare(request):
            self.assertEqual(self.model_calls(), 0)
            state, _ = self.corpus_state(job_id)
            self.assertEqual(state.state, "building")
            return original(request)

        original_index = self.native.build_rebuild_index

        def build_index(request):
            self.assertEqual(self.model_calls(), 2)
            state, snapshot = self.corpus_state(job_id)
            self.assertEqual(state.state, "ready")
            self.assertEqual(snapshot.generation, self.generation)
            self.assert_native_count(job_id, 10)
            return original_index(request)

        with (
            self.target(),
            patch.object(
                native_vector_indexes,
                "hnsw_resource_configuration_ready",
                wraps=native_vector_indexes.hnsw_resource_configuration_ready,
            ) as hnsw_check,
            patch.object(self.native, "build_rebuild_index", side_effect=build_index) as index,
            patch.object(self.native, "prepare_rebuild_layout", side_effect=prepare) as maintenance,
        ):
            result = driver.recover_startup()
        self.assertEqual(result.terminal_count, 1, result)
        hnsw_check.assert_not_called()
        maintenance.assert_called_once()
        index.assert_called_once()
        with open_connection(type(self).owner) as connection:
            self.assertTrue(inspect_index(connection, layout_name(job_id)))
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

    def test_lost_index_ack_reconciles_without_reembedding_or_rebuilding_index(self):
        job_id = self.queue_http()
        driver = self.remount()
        created_indexes = []

        def lose_index(connection, statement):
            value = execute(connection, statement)
            if statement.startswith("CREATE VECTOR INDEX"):
                created_indexes.append(statement)
                self.assertEqual(self.model_calls(), 2)
                raise TimeoutError("synthetic lost index acknowledgement")
            return value

        with self.target(), patch.object(steps, "execute", side_effect=lose_index):
            result = driver.recover_startup()
        self.assertEqual(result.terminal_count, 1, result)
        self.assertEqual(len(created_indexes), 1)
        self.assertEqual(self.model_calls(), 2)
        self.assert_terminal(job_id, "completed")
        self.assert_native_count(job_id, 10)

    def test_unknown_absent_index_keeps_source_active_and_blocks_promotion(self):
        job_id = self.queue_http()
        driver = self.remount()
        index_attempts = []

        def absent_index(connection, statement):
            if statement.startswith("CREATE VECTOR INDEX"):
                index_attempts.append(statement)
                raise TimeoutError("synthetic unresolved index")
            return execute(connection, statement)

        with self.target(), patch.object(steps, "execute", side_effect=absent_index):
            for _ in range(2):
                result = driver.recover_startup()
                self.assertEqual(result.terminal_count, 0)
                self.assertEqual(result.outcome_unknown_count, 1)
                self.assertEqual(self.model_calls(), 2)
                state, snapshot = self.corpus_state(job_id)
                self.assertEqual(state.state, "ready")
                self.assertEqual(snapshot.generation, self.generation)
                self.assert_source_readable(snapshot)
        self.assertEqual(len(index_attempts), 1)
        self.assert_native_count(job_id, 10)

    def test_cancel_during_index_ddl_preserves_source_and_unsettled_intent(self):
        job_id = self.queue_http()
        driver = self.remount()
        cancelled = False

        def cancel_after_index(connection, statement):
            nonlocal cancelled
            result = execute(connection, statement)
            if statement.startswith("CREATE VECTOR INDEX"):
                with self._client(self.endpoint()) as client:
                    response = client.post(
                        http.PATH + "/" + job_id + "/cancel",
                        headers=http.AUTHORIZATION | {"Idempotency-Key": "cancel-after-index"},
                    )
                self.assertEqual(response.status_code, 202)
                cancelled = True
            return result

        with self.target(), patch.object(steps, "execute", side_effect=cancel_after_index):
            result = driver.recover_startup()
        self.assertTrue(cancelled)
        self.assertEqual(result.terminal_count, 1, result)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 2)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "abandoned")
        self.assertEqual(snapshot.generation, self.generation)
        self.assert_source_readable(snapshot)
        with open_connection(self.runtime) as connection:
            retained = row(
                connection,
                "SELECT completion_event_id FROM memory_native_vector_steps "
                "WHERE job_id=:job AND step='index'",
                {"job": job_id},
            )
        self.assertEqual(retained, {"completion_event_id": None})
