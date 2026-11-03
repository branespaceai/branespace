"""Real Oracle replacement preserves native values, provenance and narrow grants."""

import struct
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.oracle.agents.composition.provider import OracleConversationProofProvider
from branespace.data_layer.oracle.agents.memory.initial_layout import initial_layout_name
from branespace.data_layer.oracle.database.catalog import require_catalog
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.models import native_vector_provisioning as steps
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.runtime.archive import prepare_replacement
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import MemoryForgetAction
from tests.integration.memory.revectorization_storage import test_oracle_initial_native as initial
from tests.integration.substrate.restore.oracle_native.fixture import NativeOracleRecoveryFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeRecoveryTests(NativeOracleRecoveryFixture, unittest.TestCase):
    def seed(self, dimensions=768):
        request, items, _ = self.initial_request(dimensions=dimensions)
        raw = struct.pack(
            f"<{dimensions}I", 0x3F800000, 0x80000000, 0x00000001, *([0] * (dimensions - 3))
        )
        items = tuple(replace(item, vector_f32le=raw) for item in items)
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        return request, items

    def test_native_values_receipts_and_permissions_survive_replacement(self):
        request, items = self.seed()
        self.begin_recovery()
        artifact = self.capture()
        objects = self.manifest()
        self.assertEqual(len(objects), 1)
        self.assertTrue(objects[0]["indexed"] and objects[0]["granted"])
        self.assertEqual(objects[0]["partitions"], 1)
        table = initial_layout_name(request.operation_id)
        self.assertIn((table, len(items)), artifact.fingerprint.table_counts)
        self.assertFalse(
            any(name.startswith("VECTOR$") for name, _ in artifact.fingerprint.table_counts)
        )
        with open_connection(self.operator) as connection:
            before = rows(connection, "SELECT * FROM memory_initial_vector_steps ORDER BY step")
            execute(connection, f'DELETE FROM "{table}"')
            connection.commit()
        current = self.restore(artifact)
        self.assertNotEqual(current.history_id, self.history.history_id)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                rows(connection, "SELECT * FROM memory_initial_vector_steps ORDER BY step"), before
            )
            vectors = rows(connection, f'SELECT vector_data FROM "{table}" ORDER BY memory_id')
            self.assertEqual(
                [from_native(v["vector_data"]) for v in vectors],
                [item.vector_f32le for item in items],
            )
            require_catalog(connection)
        with open_connection(self.runtime) as connection:
            self.assertEqual(len(rows(connection, f'SELECT * FROM "{table}"')), len(items))
            with self.assertRaises(self.native_error) as error:
                execute(connection, f'UPDATE "{table}" SET revision=revision')
            self.assertEqual(error.exception.args[0].code, 41900)

    def test_unacknowledged_native_effects_are_preserved_without_replay(self):
        self.uncertain_effects(after=True)

    def test_entered_steps_with_absent_effects_stay_absent(self):
        self.uncertain_effects(after=False)

    def uncertain_effects(self, *, after):
        original = steps.execute
        for prefix in ("CREATE TABLE", "GRANT ", "CREATE VECTOR INDEX"):
            request, _, _ = self.initial_request()

            def lose(connection, statement, prefix=prefix):
                if not after and statement.startswith(prefix):
                    raise TimeoutError("synthetic uncertain dispatch")
                result = original(connection, statement)
                if after and statement.startswith(prefix):
                    raise TimeoutError("synthetic lost acknowledgement")
                return result

            with patch.object(steps, "execute", side_effect=lose), self.assertRaises(TimeoutError):
                self.provisioner.prepare_initial_layout(request)
        self.begin_recovery()
        with open_connection(self.operator) as connection:
            before = rows(
                connection, "SELECT * FROM memory_initial_vector_steps ORDER BY operation_id,step"
            )
        artifact = self.capture()
        manifest = self.manifest()
        self.assertEqual(len(manifest), 3)
        expected = (
            [(True, False, False), (True, True, False), (True, True, True)]
            if after
            else [(False, False, False), (True, False, False), (True, True, False)]
        )
        self.assertEqual(
            sorted((obj["present"], obj["granted"], obj["indexed"]) for obj in manifest), expected
        )
        with patch.object(steps, "execute", side_effect=AssertionError("provisioning replay")):
            self.restore(artifact)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                rows(
                    connection,
                    "SELECT * FROM memory_initial_vector_steps ORDER BY operation_id,step",
                ),
                before,
            )
            self.assertEqual(require_catalog(connection)["native_vectors"], manifest)
            self.assertEqual(
                len(
                    rows(
                        connection,
                        "SELECT 1 FROM memory_corpus_observations WHERE disposition='reserved'",
                    )
                ),
                3,
            )

    def test_restored_native_recall_excludes_forgotten_rows(self):
        request, items = self.seed()
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.record_forget(
                owner=request.owner,
                action=MemoryForgetAction(str(uuid4()), items[0].memory_id, items[0].revision),
                outcome="forgotten",
                scope=scope,
            )
        self.begin_recovery()
        artifact = self.capture()
        current = self.restore(artifact)
        self.provider = OracleConversationProofProvider(
            self.runtime, self.initialization_identity.store_id, expected_history=current
        )
        self.addCleanup(self.provider.close)
        found = initial.OracleInitialMemoryNativeTests.native_query(self, request, items)
        self.assertEqual({v.item.memory_id for v in found}, {items[1].memory_id})
        with open_connection(self.operator) as connection:
            table = initial_layout_name(request.operation_id)
            # Forgetting is a durable exclusion, not physical erasure. The
            # archived vectors remain exact while native recall joins tombstones.
            self.assertEqual(
                {v["memory_id"] for v in rows(connection, f'SELECT memory_id FROM "{table}"')},
                {item.memory_id for item in items},
            )
            self.assertEqual(
                [
                    v["memory_id"]
                    for v in rows(connection, "SELECT memory_id FROM memory_corpus_tombstones")
                ],
                [items[0].memory_id],
            )

    def test_unknown_vector_prefix_object_is_not_treated_as_index_internal(self):
        self.seed()
        self.begin_recovery()
        with open_connection(self.operator) as connection:
            execute(connection, 'CREATE TABLE "VECTOR$UNOWNED"(id NUMBER PRIMARY KEY)')
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection)
            execute(connection, 'DROP TABLE "VECTOR$UNOWNED" PURGE')
            require_catalog(connection)

    def test_archive_authentication_and_held_copy_precede_native_replacement(self):
        self.seed()
        self.begin_recovery()
        artifact = self.capture()
        original = self.archive_path.read_bytes()
        arguments = dict(
            archive_path=self.archive_path,
            expected_archive_digest=artifact.archive_digest,
            expected_fingerprint=artifact.fingerprint,
        )
        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            self.archive_path.write_bytes(original + b"tampered")
            with self.assertRaises(CoreStorageUnavailable), prepare_replacement(lease, **arguments):
                self.fail("Corrupt archive entered replacement")
            self.archive_path.write_bytes(original)
            with prepare_replacement(lease, **arguments) as prepared:
                self.archive_path.write_bytes(b"changed after authentication")
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaisesRegex(CoreStorageUnavailable, "cannot be dispatched again"):
                    prepared.replace()
