from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseUnavailable,
    SQLiteMemoryActiveGenerationPinDatabaseBinding,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_active_generation_pin_database,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
    seal_memory_active_generation_pin_database_binding,
    seal_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
)

_PLUGIN_ID = "ai.branespace.memory.revectorization_fixture"
_PROVIDER_ID = "fixture.memory.revectorize"
_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_MEMORY_SCOPE_DIGEST = "sha256:" + ("3" * 64)
_OPERATION_NONCE = "123e4567-e89b-42d3-a456-426614174001"
_JOB_ID = "123e4567-e89b-42d3-a456-426614174002"
_JOB_AUTHORIZATION_DIGEST = "sha256:" + ("4" * 64)
_ACQUISITION_GENERATION = 7


class MemoryRevectorizationActiveGenerationPinDatabaseSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name).resolve()

    def _create_database(self) -> PluginMigration:
        migration = PluginMigration(
            migration_path="migrations/0001_memory.sql",
            sql="""
            CREATE TABLE active_generations (
                scope_id TEXT PRIMARY KEY,
                generation_pin TEXT NOT NULL,
                vector_space_digest TEXT NOT NULL
            );
            """,
        )
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            run_plugin_migrations(
                connection,
                plugin_id=_PLUGIN_ID,
                plugin_version="0.1.0",
                manifest_digest=_MANIFEST_DIGEST,
                migrations=(migration,),
            )
        finally:
            connection.close()
        return migration

    def _migration_identity(
        self,
        migration: PluginMigration,
    ) -> tuple[MemoryProviderDatabaseMigration, ...]:
        return (
            MemoryProviderDatabaseMigration(
                migration_path=migration.migration_path,
                checksum=migration.checksum,
            ),
        )

    def _revectorization_binding(
        self,
        migration: PluginMigration,
        *,
        acquisition: bool = False,
        acquisition_generation: int = _ACQUISITION_GENERATION,
    ):
        purpose = (
            MemoryRevectorizationProviderContextPinReadPurpose(
                job_id=_JOB_ID,
                job_authorization_digest=_JOB_AUTHORIZATION_DIGEST,
                acquisition_generation=acquisition_generation,
            )
            if acquisition
            else MemoryRevectorizationStartPinReadPurpose()
        )
        return seal_memory_revectorization_active_generation_pin_database_binding(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            contract_steward_plugin_id=(MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID),
            contract_id=MEMORY_REVECTORIZE_CONTRACT_ID,
            contract_digest=MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            plugin_version="0.1.0",
            provider_activated_manifest_digest=_MANIFEST_DIGEST,
            provider_runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            activation_event_id=_ACTIVATION_EVENT_ID,
            memory_scope_digest=_MEMORY_SCOPE_DIGEST,
            operation_nonce=_OPERATION_NONCE,
            read_purpose=purpose,
            migrations=self._migration_identity(migration),
        )

    def _legacy_binding(self, migration: PluginMigration):
        return seal_memory_active_generation_pin_database_binding(
            caller_plugin_id="ai.branespace.agent.fixture",
            caller_activated_manifest_digest="sha256:" + ("5" * 64),
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_steward_plugin_id=MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=MEMORY_RECALL_CONTRACT_ID,
            contract_digest=MEMORY_RECALL_CONTRACT_DIGEST,
            plugin_version="0.1.0",
            provider_activated_manifest_digest=_MANIFEST_DIGEST,
            provider_runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            activation_event_id=_ACTIVATION_EVENT_ID,
            participant_ordinal=0,
            participant_required=True,
            memory_scope_digest=_MEMORY_SCOPE_DIGEST,
            recipient_digest="sha256:" + ("6" * 64),
            downstream_flow_digest="sha256:" + ("7" * 64),
            policy_digest="sha256:" + ("8" * 64),
            limits_digest="sha256:" + ("9" * 64),
            operation_nonce=_OPERATION_NONCE,
            migrations=self._migration_identity(migration),
        )

    def _assert_sanitized(self, raised: BaseException) -> None:
        self.assertIs(type(raised), MemoryProviderDatabaseUnavailable)
        self.assertEqual(str(raised), MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)
        self.assertIsNone(raised.__cause__)
        self.assertIsNone(raised.__context__)

    def test_revectorization_seal_executes_only_a_known_query_only_read(self) -> None:
        migration = self._create_database()
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            connection.execute(
                """
                INSERT INTO active_generations (
                    scope_id,
                    generation_pin,
                    vector_space_digest
                ) VALUES (?, ?, ?)
                """,
                ("personal", "generation-private", "sha256:" + ("a" * 64)),
            )
        finally:
            connection.close()

        binding = self._revectorization_binding(migration)
        sealed = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=binding,
        )
        self.assertIs(type(sealed), SQLiteMemoryActiveGenerationPinDatabaseBinding)
        self.assertIs(sealed.preflight_binding, binding)
        controller = SQLiteMemoryProviderDatabaseController(binding=sealed)
        self.assertIs(controller.mode, MemoryProviderDatabaseMode.READ)
        self.assertEqual(
            controller.with_transaction(
                lambda database: database.fetch_one(
                    """
                    SELECT generation_pin, vector_space_digest
                    FROM active_generations
                    WHERE scope_id = ?
                    """.strip(),
                    ("personal",),
                )
            ),
            ("generation-private", "sha256:" + ("a" * 64)),
        )
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(len(snapshot.sessions), 1)
        self.assertIs(
            snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
        )

        write_controller = SQLiteMemoryProviderDatabaseController(binding=sealed)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as denied:
            write_controller.with_transaction(
                lambda database: database.execute(
                    "DELETE FROM active_generations WHERE scope_id = ?",
                    ("personal",),
                )
            )
        self._assert_sanitized(denied.exception)

    def test_sqlite_seal_domain_separates_legacy_and_revectorization_shapes(
        self,
    ) -> None:
        migration = self._create_database()
        legacy = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._legacy_binding(migration),
        )
        revectorization = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._revectorization_binding(migration),
        )

        self.assertNotEqual(legacy.seal_digest, revectorization.seal_digest)
        forged = SQLiteMemoryActiveGenerationPinDatabaseBinding(
            preflight_binding=legacy.preflight_binding,
            app_home=revectorization.app_home,
            database_path=revectorization.database_path,
            database_identity=revectorization.database_identity,
            seal_digest=revectorization.seal_digest,
        )
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            SQLiteMemoryProviderDatabaseController(binding=forged)
        self._assert_sanitized(raised.exception)

    def test_start_and_acquisition_purposes_have_distinct_sqlite_seals(self) -> None:
        migration = self._create_database()
        start = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._revectorization_binding(migration),
        )
        acquisition = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._revectorization_binding(migration, acquisition=True),
        )
        next_acquisition = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._revectorization_binding(
                migration,
                acquisition=True,
                acquisition_generation=_ACQUISITION_GENERATION + 1,
            ),
        )

        self.assertNotEqual(start.seal_digest, acquisition.seal_digest)
        self.assertNotEqual(acquisition.seal_digest, next_acquisition.seal_digest)
        object.__setattr__(
            acquisition.preflight_binding.read_purpose,
            "job_authorization_digest",
            "sha256:" + ("b" * 64),
        )
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            SQLiteMemoryProviderDatabaseController(binding=acquisition)
        self._assert_sanitized(raised.exception)

    def test_revectorization_seal_rejects_migration_drift_and_wrong_type(self) -> None:
        migration = self._create_database()
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=_PLUGIN_ID))
        try:
            connection.execute(
                f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ?",
                ("f" * 64,),
            )
        finally:
            connection.close()

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as drifted:
            seal_existing_memory_active_generation_pin_database(
                app_home=self.home,
                binding=self._revectorization_binding(migration),
            )
        self._assert_sanitized(drifted.exception)

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as wrong_type:
            seal_existing_memory_active_generation_pin_database(
                app_home=self.home,
                binding=object(),  # type: ignore[arg-type]
            )
        self._assert_sanitized(wrong_type.exception)


if __name__ == "__main__":
    unittest.main()
