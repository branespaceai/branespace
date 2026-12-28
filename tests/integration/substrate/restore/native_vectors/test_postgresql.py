"""Exact native vector values, object custody and unresolved attempts survive recovery."""

import os
import struct
import unittest
from dataclasses import replace
from unittest.mock import patch

from psycopg import sql

from branespace.data_layer.postgresql.agents.memory.initial_layout import initial_layout_name
from branespace.data_layer.postgresql.database.catalog import require_catalog
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.models import native_vector_provisioning as steps
from branespace.data_layer.postgresql.models.native_vector_layout import from_native
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutOutcomeUnknown
from tests.integration.substrate.restore.native_vectors.fixture import NativeRecoveryFixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"), "Disposable PostgreSQL tools required"
)
class PostgreSQLVectorRecoveryTests(NativeRecoveryFixture, unittest.TestCase):
    def seed(self, dimensions=768):
        request, items, _ = self.initial_request(dimensions=dimensions)
        raw = struct.pack(
            f"<{dimensions}I", 0x3F800000, 0x80000000, 0x00000001, *([0] * (dimensions - 3))
        )
        items = tuple(replace(item, vector_f32le=raw) for item in items)
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        return request, items

    def test_native_memory_values_receipts_and_catalog_survive_actual_replacement(self):
        request, items = self.seed()
        self.begin_recovery()
        artifact = self.capture()
        objects = self.manifest()
        self.assertEqual(len(objects), 1)
        self.assertTrue(objects[0]["indexed"] and objects[0]["granted"])
        table = initial_layout_name(request.operation_id)
        self.assertIn((table, len(items)), artifact.fingerprint.table_counts)
        with open_connection(self.operator) as connection:
            retained = connection.execute(
                "SELECT * FROM memory_initial_vector_steps ORDER BY step"
            ).fetchall()
            connection.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))
        current = self.restore(artifact)
        self.assertNotEqual(current.history_id, self.history.history_id)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT * FROM memory_initial_vector_steps ORDER BY step"
                ).fetchall(),
                retained,
            )
            rows = connection.execute(
                sql.SQL("SELECT vector_data::real[] AS vector_data FROM {}").format(
                    sql.Identifier(table)
                )
            ).fetchall()
            self.assertEqual(
                [from_native(row["vector_data"]) for row in rows],
                [item.vector_f32le for item in items],
            )
            require_catalog(connection)
        with open_connection(self.runtime) as connection:
            connection.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchall()
            with self.assertRaises(self.native_error) as error:
                connection.execute(
                    sql.SQL("UPDATE {} SET revision=revision").format(sql.Identifier(table))
                )
            self.assertEqual(error.exception.sqlstate, "42501")

    def test_unacknowledged_table_grant_and_index_remain_unacknowledged(self):
        original = steps.execute_ddl
        expected = []
        for prefix in ("DO $tracked_table$", "GRANT ", "CREATE INDEX"):
            request, _, _ = self.initial_request()
            fault = TimeoutError("synthetic lost acknowledgement")

            def lose(connection, statement, prefix=prefix, fault=fault):
                original(connection, statement)
                if statement.as_string(connection).startswith(prefix):
                    raise fault

            with (
                patch.object(steps, "execute_ddl", side_effect=lose),
                self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
            ):
                self.provisioner.prepare_initial_layout(request)
            self.assertIs(raised.exception.__cause__, fault)
            expected.append(request)
        self.begin_recovery()
        with open_connection(self.operator) as connection:
            before = connection.execute(
                "SELECT * FROM memory_initial_vector_steps ORDER BY operation_id,step"
            ).fetchall()
        artifact = self.capture()
        self.assertEqual(len(self.manifest()), 3)
        with patch.object(steps, "execute_ddl", side_effect=AssertionError("provisioning replay")):
            self.restore(artifact)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT * FROM memory_initial_vector_steps ORDER BY operation_id,step"
                ).fetchall(),
                before,
            )
            for request in expected:
                receipt = connection.execute(
                    "SELECT disposition FROM memory_corpus_observations WHERE observation_id=%s",
                    (request.observation.observation_id,),
                ).fetchone()
                self.assertEqual(receipt["disposition"], "reserved")

    def test_entered_steps_without_native_effect_remain_absent(self):
        original = steps.execute_ddl
        for prefix in ("DO $tracked_table$", "GRANT ", "CREATE INDEX"):
            request, _, _ = self.initial_request()
            fault = TimeoutError("synthetic uncertain dispatch before effect")

            def fail_before(connection, statement, prefix=prefix, fault=fault):
                if statement.as_string(connection).startswith(prefix):
                    raise fault
                original(connection, statement)

            with (
                patch.object(steps, "execute_ddl", side_effect=fail_before),
                self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
            ):
                self.provisioner.prepare_initial_layout(request)
            self.assertIs(raised.exception.__cause__, fault)
        self.begin_recovery()
        artifact = self.capture()
        before = self.manifest()
        self.assertEqual(
            sorted((o["present"], o["granted"], o["indexed"]) for o in before),
            [(False, False, False), (True, False, False), (True, True, False)],
        )
        self.restore(artifact)
        with open_connection(self.operator) as connection:
            self.assertEqual(require_catalog(connection)["native_vectors"], before)
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) AS n FROM memory_initial_vector_steps WHERE completion_event_id IS NULL"
                ).fetchone()["n"],
                3,
            )

    def test_two_memories_and_message_generation_keep_exact_native_layouts(self):
        self.seed(768)
        self.seed(1536)
        from types import MethodType

        from branespace.data_layer.postgresql.models.native_vector_provisioning import (
            PostgreSQLNativeVectorLayoutProvisioner,
        )
        from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
        from tests.integration.relevance.native_vectors.test_postgresql import (
            PostgreSQLNativeVectorTests,
        )

        self.publish = MethodType(NativeMessageVectorFixture.publish, self)
        self.provisioner = PostgreSQLNativeVectorLayoutProvisioner(
            self.operator, self.runtime, self.revision
        )
        request, _query, vectors = PostgreSQLNativeVectorTests.ready(self, count=8)
        tables = (
            "relevance_vector_artifacts",
            "relevance_vector_payloads",
            "relevance_vector_memberships",
            "relevance_vector_changes",
            "relevance_native_vector_slots",
            "relevance_native_vector_slot_state",
            "relevance_native_vector_bindings",
        )
        with open_connection(self.operator) as connection:
            require_catalog(connection, profile="personal")
            retained = {
                table: connection.execute(
                    sql.SQL("SELECT * FROM {} ORDER BY 1,2").format(sql.Identifier(table))
                ).fetchall()
                for table in tables
            }
            self.assertEqual(len(retained["relevance_vector_payloads"]), len(vectors))
        self.begin_recovery()
        artifact = self.capture()
        self.assertEqual({obj["family"] for obj in self.manifest()}, {"message", "memory-initial"})
        self.restore(artifact)
        with open_connection(self.operator) as connection:
            for table in tables:
                self.assertEqual(
                    connection.execute(
                        sql.SQL("SELECT * FROM {} ORDER BY 1,2").format(sql.Identifier(table))
                    ).fetchall(),
                    retained[table],
                )
            rows = connection.execute(
                "SELECT message_id,vector_data FROM relevance_message_vectors WHERE job_id=%s",
                (request.job_id,),
            ).fetchall()
            self.assertEqual(
                {row["message_id"]: row["vector_data"] for row in rows},
                {v.message_id: v.vector_f32le for v in vectors},
            )

    def test_empty_native_manifest_roundtrips_current_static_schema(self):
        self.begin_recovery()
        artifact = self.capture()
        self.assertEqual(self.manifest(), [])
        self.restore(artifact)

    def test_unjournaled_object_and_missing_settled_index_deny_capture(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        request, _ = self.seed()
        self.begin_recovery()
        with open_connection(self.operator) as connection:
            connection.execute("CREATE TABLE bmo_unowned(id TEXT PRIMARY KEY)")
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()
        self.assertFalse(self.archive_path.exists())
        with open_connection(self.operator) as connection:
            connection.execute("DROP TABLE bmo_unowned")
            connection.execute(
                sql.SQL("DROP INDEX {}").format(
                    sql.Identifier(initial_layout_name(request.operation_id) + "_a")
                )
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()
        self.assertFalse(self.archive_path.exists())

    def test_failure_after_native_removal_stays_unknown_and_never_replays(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            NativeRestoreOutcomeUnknown,
            prepare_replacement,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        request, _ = self.seed()
        self.begin_recovery()
        artifact = self.capture()
        original = self.tools._run
        calls = []

        def fail_replace(kind, arguments, **kwargs):
            if kind == "pg_restore" and "--single-transaction" in arguments:
                calls.append(kind)
                raise CoreStorageUnavailable("synthetic unavailable replacement")
            return original(kind, arguments, **kwargs)

        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            with (
                patch.object(type(self.tools), "_run", side_effect=fail_replace),
                prepare_replacement(
                    lease,
                    self.tools,
                    self.operator,
                    self.archive_path,
                    artifact.archive_digest,
                    artifact.fingerprint,
                ) as prepared,
            ):
                with self.assertRaises(NativeRestoreOutcomeUnknown):
                    prepared.replace()
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()
            self.assertTrue(lease._unknown)
        self.assertEqual(calls, ["pg_restore"])
        with open_connection(self.operator) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT to_regclass(%s) AS name", (initial_layout_name(request.operation_id),)
                ).fetchone()["name"]
            )
            self.assertGreater(
                connection.execute("SELECT COUNT(*) AS n FROM memory_corpus_vectors").fetchone()[
                    "n"
                ],
                0,
            )
        self.assertNotEqual(self.namespace.inspect()[1], "ready")

    def test_prepared_archive_cannot_be_retargeted_by_rewriting_its_path(self):
        from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.seed()
        self.begin_recovery()
        artifact = self.capture()
        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            with (
                self.assertRaises(CoreStorageUnavailable),
                prepare_replacement(
                    lease,
                    self.tools,
                    self.operator,
                    self.archive_path,
                    "0" * 64,
                    artifact.fingerprint,
                ),
            ):
                self.fail("unverified archive reached replacement")
            with prepare_replacement(
                lease,
                self.tools,
                self.operator,
                self.archive_path,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared:
                self.archive_path.write_bytes(b"replaced bytes at same path")
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()

    def test_foreign_reference_blocks_native_removal_without_cascading(self):
        from uuid import uuid4

        from branespace.data_layer.postgresql.database.native_tools import (
            NativeRestoreOutcomeUnknown,
            prepare_replacement,
        )

        request, _ = self.seed()
        self.begin_recovery()
        artifact = self.capture()
        sentinel = "foreign_" + uuid4().hex
        table = initial_layout_name(request.operation_id)

        def clean():
            with open_connection(self.operator) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(sentinel))
                )

        with open_connection(self.operator) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(sentinel)))
            self.addCleanup(clean)
            connection.execute(
                sql.SQL(
                    "CREATE TABLE {}.sentinel (scope_key TEXT, generation_pin TEXT, memory_id TEXT, "
                    "revision BIGINT, FOREIGN KEY(scope_key,generation_pin,memory_id,revision) "
                    "REFERENCES {}(scope_key,generation_pin,memory_id,revision))"
                ).format(sql.Identifier(sentinel), sql.Identifier(table))
            )
        with (
            self.namespace.restoration(
                expected_history=self.history, departed=self.departed
            ) as lease,
            prepare_replacement(
                lease,
                self.tools,
                self.operator,
                self.archive_path,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared,
            self.assertRaises(NativeRestoreOutcomeUnknown),
        ):
            prepared.replace()
        with open_connection(self.operator) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT to_regclass(%s) AS name", (sentinel + ".sentinel",)
                ).fetchone()["name"]
            )
            self.assertIsNotNone(
                connection.execute("SELECT to_regclass(%s) AS name", (table,)).fetchone()["name"]
            )

    def test_forgotten_memory_stays_excluded_from_native_recall_after_restore(self):
        from uuid import uuid4

        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.kernel.ports.memory.corpus import MemoryForgetAction

        request, items = self.seed()
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.record_forget(
                owner=request.owner,
                action=MemoryForgetAction(str(uuid4()), items[0].memory_id, items[0].revision),
                outcome="forgotten",
                scope=scope,
            )
        expected = {items[1].memory_id}
        self.assertEqual(
            {row.item.memory_id for row in self.native_query(request, items)}, expected
        )
        self.begin_recovery()
        artifact = self.capture()
        current = self.restore(artifact)
        # Exact test-only admission to inspect the restored data-layer contract.
        # This does not resume a product session or reconfirm any user permission.
        self.provider = PostgreSQLConversationProofProvider(
            self.runtime, self.initialization_identity.store_id, expected_history=current
        )
        self.assertEqual(
            {row.item.memory_id for row in self.native_query(request, items)}, expected
        )
