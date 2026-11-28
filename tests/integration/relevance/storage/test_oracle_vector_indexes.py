"""Explicit Oracle index setup reconciles lost acknowledgements from the actual catalog."""

import unittest
from unittest.mock import patch

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutOutcomeUnknown
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_message_vectors import vector_space
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row
    from branespace.data_layer.oracle.models import embedding_space_setup as setup
    from branespace.data_layer.oracle.models.embedding_spaces import table_name


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeVectorIndexTests(NativeOracleVectorFixture, unittest.TestCase):
    def space(self):
        return ModelEmbeddingVectorSpace.from_payload(
            {**vector_space().payload, "model_id": self._testMethodName}
        )

    def test_lost_ddl_acknowledgement_reconciles_without_repeating_the_statement(self):
        space = self.space()
        steps = ("CREATE TABLE", "GRANT SELECT,INSERT", "CREATE VECTOR INDEX")
        calls = []

        def lose(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            for step in steps:
                if statement.startswith(step):
                    calls.append(step)
                    raise RuntimeError(f"Lost acknowledgement for {step}")
            return result

        with patch.object(setup, "execute", side_effect=lose):
            for step in steps:
                with self.assertRaisesRegex(RuntimeError, f"Lost acknowledgement for {step}"):
                    self.provisioner.configure_message_space(space)
            with patch.object(
                setup,
                "require_hnsw_resource_configuration",
                wraps=setup.require_hnsw_resource_configuration,
            ) as preflight:
                self.provisioner.configure_message_space(space)
        preflight.assert_not_called()
        self.assertEqual(calls, list(steps))

    def test_interrupted_step_without_matching_object_is_not_replayed(self):
        space = self.space()

        def interrupted(connection, statement, *args, **kwargs):
            if statement.startswith("CREATE VECTOR INDEX"):
                raise RuntimeError("synthetic interrupted index")
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(setup, "execute", side_effect=interrupted),
            self.assertRaisesRegex(RuntimeError, "interrupted"),
        ):
            self.provisioner.configure_message_space(space)
        with (
            patch.object(setup, "execute", side_effect=AssertionError("replayed")),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown),
        ):
            self.provisioner.configure_message_space(space)

    def test_unknown_existing_table_is_never_adopted(self):
        space = self.space()
        with open_connection(self.owner) as connection:
            execute(connection, f'CREATE TABLE "{table_name(space)}" (a NUMBER)')
            try:
                with self.assertRaisesRegex(CoreStorageUnavailable, "already in use"):
                    self.provisioner.configure_message_space(space)
                self.assertIsNone(
                    row(
                        connection,
                        "SELECT 1 FROM message_embedding_spaces WHERE space_digest=:1",
                        (space.digest,),
                    )
                )
            finally:
                execute(connection, f'DROP TABLE "{table_name(space)}" PURGE')
