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

    def test_two_lost_ddl_replies_complete_in_single_wake_without_replay(self):
        job_id = self.queue_http()
        driver = self.remount()
        counts = []
        lost = []
        original = steps.execute_ddl

        def lose_table_and_index(connection, statement):
            rendered = statement.as_string(connection)
            counts.append(rendered)
            original(connection, statement)
            if "CREATE TABLE " in rendered:
                lost.append("table")
                raise TimeoutError("synthetic lost reply for table")
            if rendered.startswith("CREATE INDEX"):
                lost.append("index")
                raise TimeoutError("synthetic lost reply for index")

        with self.target(), patch.object(steps, "execute_ddl", side_effect=lose_table_and_index):
            result = driver.recover_startup()

        self.assertEqual(result.terminal_count, 1, result)
        self.assertEqual(lost, ["table", "index"])
        self.assertEqual(len(counts), 3)
        self.assertEqual(sum("CREATE TABLE " in v for v in counts), 1)
        self.assertEqual(sum(v.startswith("GRANT ") for v in counts), 1)
        self.assertEqual(sum(v.startswith("CREATE INDEX") for v in counts), 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)

    def test_absent_index_check_again_reconciles_without_ddl_or_reembedding(self):
        from uuid import uuid4

        from branespace.app.server.features.operational_status.composition import (
            AppOperationalEndpoint,
        )
        from branespace.data_layer.postgresql.agents.memory.native_indexes import create_index_sql
        from branespace.data_layer.postgresql.models.native_vector_catalog import extension_profile

        job_id = self.queue_http()
        driver = self.remount()
        ddl_log: list[str] = []
        original = steps.execute_ddl

        def absent_index(connection, statement):
            rendered = statement.as_string(connection)
            ddl_log.append(rendered)
            if rendered.startswith("CREATE INDEX"):
                raise TimeoutError("synthetic unresolved index")
            original(connection, statement)

        with self.target(), patch.object(steps, "execute_ddl", side_effect=absent_index):
            result = driver.recover_startup()

        self.assertEqual(result.outcome_unknown_count, 1)
        self.assertEqual(sum(v.startswith("CREATE INDEX") for v in ddl_log), 1)
        self.assertEqual(self.model_calls(), 2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            auth_before = session.memory_authorizations.get(job_id)
            assert auth_before is not None
            gen_before = auth_before.acquisition_generation

        op = AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.fixture.mounted_runtime,
            plugin_source_roots=(self.fixture.source_root,),
            memory_native_vector_layouts=self.provisioner,
            storage_provider=self.provider,
        )
        [failure] = op.status()["failures"]
        self.assertEqual(
            failure["detail"],
            "The new index hasn’t been confirmed. Your current index is still in use.",
        )

        # Check again while index is still absent -> zero DDL, inconclusive, same acquisition.
        with patch.object(steps, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            absent_res = op.recover(
                failure_id=failure["id"],
                action_id="check_memory_native_step",
                expected_revision=failure["revision"],
                request_id=str(uuid4()),
            )
        self.assertFalse(absent_res["resolved"])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_authorizations.get(job_id).acquisition_generation, gen_before
            )

        # Finish the index externally (simulating a slow background CREATE INDEX finishing).
        with open_connection(self.operator) as connection:
            ext = extension_profile(connection)
            original(connection, create_index_sql(layout_name(job_id), ext["schema"]))

        # Check again reconciles exact catalog with zero DDL, resolves warning, and startup promotes.
        with patch.object(steps, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            ok_res = op.recover(
                failure_id=failure["id"],
                action_id="check_memory_native_step",
                expected_revision=absent_res["failure"]["revision"],
                request_id=str(uuid4()),
            )
            self.assertTrue(ok_res["resolved"])
            self.assertEqual(op.status()["unresolved_count"], 0)
            with self.target():
                done = driver.recover_startup()
        self.assertEqual(done.terminal_count, 1, done)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)

    def test_definite_pre_ddl_refusal_stops_in_single_acquisition_without_embeddings(self):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorPreconditionUnavailable,
        )

        job_id = self.queue_http()
        driver = self.remount()
        with (
            self.target(),
            patch.object(
                self.provisioner,
                "prepare_rebuild_layout",
                side_effect=MemoryNativeVectorPreconditionUnavailable("definite refusal"),
            ) as prepare_mock,
        ):
            drive = driver.wake_job(job_id=job_id)

        self.assertEqual(drive.state.value, "live_unavailable")
        self.assertEqual(drive.runner_attempt_count, 1)
        prepare_mock.assert_called_once()
        self.assertEqual(self.model_calls(), 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.memory_authorizations.get(job_id).acquisition_generation, 1)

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
