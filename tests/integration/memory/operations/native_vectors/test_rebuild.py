"""Actual Memory revectorization with native PostgreSQL shadow generations."""

import os
import unittest
from unittest.mock import patch

from psycopg import sql

from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
)
from branespace.data_layer.postgresql.agents.memory.native_layout import layout_name
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.models import native_vector_provisioning as steps
from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
    PostgreSQLMemoryFixture,
)
from tests.integration.memory.revectorization_execution import (
    test_selected_actual_rebuild as selected,
)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE"),
    "PostgreSQL and actual Memory plugin required",
)
class PostgreSQLNativeMemoryRebuildTests(
    PostgreSQLMemoryFixture, selected.SelectedActualRebuildTests
):
    setUp = selected.SelectedActualRebuildTests.setUp
    setup_storage = PostgreSQLMemoryFixture.setUp

    def reopen(self):
        return self.provider

    def remount(self):
        selected.SelectedActualRebuildTests.remount(self)
        return _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=self.provisioner,
        )

    def test_native_rebuild_prepares_before_embedding_indexes_then_promotes(self):
        job_id = self.queue_http()
        driver = self.remount()
        original_prepare = self.provisioner.prepare_rebuild_layout
        original_index = self.provisioner.build_rebuild_index

        def prepare(request):
            self.assertEqual(self.model_calls(), 0)
            self.assertEqual(self.corpus_state(job_id)[0].state, "building")
            return original_prepare(request)

        def index(request):
            self.assertEqual(self.model_calls(), 2)
            state, snapshot = self.corpus_state(job_id)
            self.assertEqual(state.state, "ready")
            self.assertEqual(snapshot.generation, self.generation)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    len(
                        session.memory_corpus.read_page(
                            owner=self.owner,
                            generation_pin=self.generation.generation_pin,
                            high_water_sequence=snapshot.high_water_sequence,
                            exclude_causal_id="other",
                            limit=8,
                        )
                    ),
                    8,
                )
            return original_index(request)

        with (
            self.target(),
            patch.object(
                self.provisioner, "prepare_rebuild_layout", side_effect=prepare
            ) as preparation,
            patch.object(
                self.provisioner, "build_rebuild_index", side_effect=index
            ) as construction,
        ):
            result = driver.recover_startup()
        self.assertEqual(result.terminal_count, 1, result)
        preparation.assert_called_once()
        construction.assert_called_once()
        self.assert_terminal(job_id, "completed")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(snapshot.generation, state.target)
        with open_connection(self.runtime) as connection:
            self.assertEqual(
                connection.execute(
                    sql.SQL("SELECT COUNT(*) AS n FROM {}").format(
                        sql.Identifier(layout_name(job_id))
                    )
                ).fetchone()["n"],
                10,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            profile = session.memory_corpus.native_search_profile(
                owner=self.owner, generation_pin=state.target.generation_pin
            )
            page = session.memory_corpus.read_page(
                owner=self.owner,
                generation_pin=state.target.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="other",
                limit=8,
            )
            found = session.memory_corpus.search_native(
                owner=self.owner,
                generation_pin=state.target.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="other",
                profile=profile,
                query_f32le=page[0].item.vector_f32le,
                limit=8,
            )
        self.assertEqual(len(found), 8)
        self.assertEqual(self.model_calls(), 2)
        self.assertFalse(self.private_database.exists())

    def test_lost_index_ack_reconciles_without_reembedding_or_ddl_replay(self):
        job_id = self.queue_http()
        driver = self.remount()
        counts = []
        original = steps.execute_ddl

        def lose(connection, statement):
            counts.append(statement.as_string(connection))
            original(connection, statement)
            if counts[-1].startswith("CREATE INDEX"):
                state, snapshot = self.corpus_state(job_id)
                self.assertEqual(state.state, "ready")
                self.assertEqual(snapshot.generation, self.generation)
                raise TimeoutError("synthetic lost index acknowledgement")

        with self.target(), patch.object(steps, "execute_ddl", side_effect=lose):
            result = driver.recover_startup()
        # The existing recovery owner reacquires in this call and inspects the
        # completed index. No extra DDL or embedding is dispatched.
        self.assertEqual(result.terminal_count, 1, result)
        self.assertEqual(len(counts), 3)
        self.assertEqual(sum(v.startswith("CREATE INDEX") for v in counts), 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)

    def test_unknown_absent_index_keeps_source_active_and_is_not_retried(self):
        job_id = self.queue_http()
        driver = self.remount()
        attempts = []
        original = steps.execute_ddl

        def absent(connection, statement):
            if statement.as_string(connection).startswith("CREATE INDEX"):
                attempts.append(statement)
                raise TimeoutError("synthetic unresolved index")
            original(connection, statement)

        with self.target(), patch.object(steps, "execute_ddl", side_effect=absent):
            for _ in range(2):
                result = driver.recover_startup()
                self.assertEqual(result.terminal_count, 0, result)
                self.assertEqual(result.outcome_unknown_count, 1, result)
                state, snapshot = self.corpus_state(job_id)
                self.assertEqual(state.state, "ready")
                self.assertEqual(snapshot.generation, self.generation)
                self.assertEqual(self.model_calls(), 2)
        self.assertEqual(len(attempts), 1)

    def test_promoted_native_rebuild_survives_closed_database_replacement(self):
        from tests.integration.substrate.restore.native_vectors.fixture import NativeRecoveryFixture

        job_id = self.queue_http()
        driver = self.remount()
        with self.target():
            self.assertEqual(driver.recover_startup().terminal_count, 1)
        self.assert_terminal(job_id, "completed")
        NativeRecoveryFixture.begin_recovery(self)
        artifact = NativeRecoveryFixture.capture(self)
        objects = NativeRecoveryFixture.manifest(self)
        self.assertEqual([item["family"] for item in objects], ["memory-rebuild"])
        self.assertEqual(dict(artifact.fingerprint.table_counts)[layout_name(job_id)], 10)
        NativeRecoveryFixture.restore(self, artifact)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT state FROM memory_corpus_rebuilds WHERE job_id=%s", (job_id,)
                ).fetchone()["state"],
                "promoted",
            )
            self.assertEqual(
                connection.execute(
                    sql.SQL("SELECT COUNT(*) AS n FROM {}").format(
                        sql.Identifier(layout_name(job_id))
                    )
                ).fetchone()["n"],
                10,
            )
