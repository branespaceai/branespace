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
    SQLiteMemoryProviderDatabaseBinding,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_active_generation_pin_database,
    seal_existing_memory_provider_database,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    seal_memory_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
    seal_memory_provider_database_binding,
)

_PLUGIN_ID = "ai.branespace.memory.fixture"
_OTHER_PLUGIN_ID = "ai.branespace.memory.other"
_PROVIDER_ID = "fixture.memory.provider"
_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_OPERATION_NONCE = "123e4567-e89b-42d3-a456-426614174001"
_FINAL_OPERATION_BINDING_DIGEST = "sha256:" + ("4" * 64)
_PROFILE_DIGESTS = tuple("sha256:" + (value * 64) for value in "56789")


class MemoryActiveGenerationPinDatabaseSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name).resolve()
        self._migrations: dict[str, PluginMigration] = {}

    def _create_database(
        self,
        *,
        plugin_id: str = _PLUGIN_ID,
    ) -> PluginMigration:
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
        connection = connect_plugin_database(plugin_database_path(self.home, plugin_id=plugin_id))
        try:
            run_plugin_migrations(
                connection,
                plugin_id=plugin_id,
                plugin_version="0.1.0",
                manifest_digest=_PROVIDER_MANIFEST_DIGEST,
                migrations=(migration,),
            )
        finally:
            connection.close()
        self._migrations[plugin_id] = migration
        return migration

    def _pin_binding(
        self,
        *,
        plugin_id: str = _PLUGIN_ID,
        migration: PluginMigration | None = None,
    ) -> MemoryActiveGenerationPinDatabaseBinding:
        selected_migration = migration or self._migrations[plugin_id]
        return seal_memory_active_generation_pin_database_binding(
            caller_plugin_id="ai.branespace.agent.fixture",
            caller_activated_manifest_digest=_CALLER_MANIFEST_DIGEST,
            provider_id=_PROVIDER_ID,
            provider_plugin_id=plugin_id,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_steward_plugin_id=MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=MEMORY_RECALL_CONTRACT_ID,
            contract_digest=MEMORY_RECALL_CONTRACT_DIGEST,
            plugin_version="0.1.0",
            provider_activated_manifest_digest=_PROVIDER_MANIFEST_DIGEST,
            provider_runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            activation_event_id=_ACTIVATION_EVENT_ID,
            participant_ordinal=0,
            participant_required=True,
            memory_scope_digest=_PROFILE_DIGESTS[0],
            recipient_digest=_PROFILE_DIGESTS[1],
            downstream_flow_digest=_PROFILE_DIGESTS[2],
            policy_digest=_PROFILE_DIGESTS[3],
            limits_digest=_PROFILE_DIGESTS[4],
            operation_nonce=_OPERATION_NONCE,
            migrations=(
                MemoryProviderDatabaseMigration(
                    migration_path=selected_migration.migration_path,
                    checksum=selected_migration.checksum,
                ),
            ),
        )

    def _final_binding(self, migration: PluginMigration):
        return seal_memory_provider_database_binding(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_steward_plugin_id=MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=MEMORY_RECALL_CONTRACT_ID,
            contract_digest=MEMORY_RECALL_CONTRACT_DIGEST,
            plugin_version="0.1.0",
            activated_manifest_digest=_PROVIDER_MANIFEST_DIGEST,
            runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            activation_event_id=_ACTIVATION_EVENT_ID,
            operation_binding_digest=_FINAL_OPERATION_BINDING_DIGEST,
            migrations=(
                MemoryProviderDatabaseMigration(
                    migration_path=migration.migration_path,
                    checksum=migration.checksum,
                ),
            ),
        )

    def _assert_sanitized(self, raised: BaseException) -> None:
        self.assertIs(type(raised), MemoryProviderDatabaseUnavailable)
        self.assertEqual(str(raised), MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)
        self.assertIsNone(raised.__cause__)
        self.assertIsNone(raised.__context__)

    def test_sibling_seal_is_existing_only_exact_and_repr_hidden(self) -> None:
        migration = PluginMigration(
            migration_path="migrations/0001_memory.sql",
            sql="CREATE TABLE active_generations (scope_id TEXT PRIMARY KEY);",
        )
        missing_path = plugin_database_path(self.home, plugin_id=_PLUGIN_ID)
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as missing:
            seal_existing_memory_active_generation_pin_database(
                app_home=self.home,
                binding=self._pin_binding(migration=migration),
            )
        self._assert_sanitized(missing.exception)
        self.assertFalse(missing_path.exists())

        created = self._create_database()
        pin_binding = self._pin_binding(migration=created)
        sealed = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=pin_binding,
        )
        self.assertIs(type(sealed), SQLiteMemoryActiveGenerationPinDatabaseBinding)
        self.assertIs(sealed.preflight_binding, pin_binding)
        self.assertNotIn(str(self.home), repr(sealed))
        self.assertNotIn(_PLUGIN_ID, repr(sealed))

    def test_pin_and_final_database_sealers_reject_cross_use(self) -> None:
        migration = self._create_database()
        pin_binding = self._pin_binding()
        final_binding = self._final_binding(migration)

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as pin_as_final:
            seal_existing_memory_provider_database(
                app_home=self.home,
                binding=pin_binding,  # type: ignore[arg-type]
            )
        self._assert_sanitized(pin_as_final.exception)

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as final_as_pin:
            seal_existing_memory_active_generation_pin_database(
                app_home=self.home,
                binding=final_binding,  # type: ignore[arg-type]
            )
        self._assert_sanitized(final_as_pin.exception)

    def test_sqlite_seals_are_domain_separated_and_tampering_fails_closed(self) -> None:
        migration = self._create_database()
        pin_binding = self._pin_binding()
        final_binding = self._final_binding(migration)
        sealed_pin = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=pin_binding,
        )
        sealed_final = seal_existing_memory_provider_database(
            app_home=self.home,
            binding=final_binding,
        )
        self.assertNotEqual(sealed_pin.seal_digest, sealed_final.seal_digest)

        forged_pin = SQLiteMemoryActiveGenerationPinDatabaseBinding(
            preflight_binding=final_binding,  # type: ignore[arg-type]
            app_home=sealed_pin.app_home,
            database_path=sealed_pin.database_path,
            database_identity=sealed_pin.database_identity,
            seal_digest=sealed_pin.seal_digest,
        )
        forged_final = SQLiteMemoryProviderDatabaseBinding(
            operation_binding=pin_binding,  # type: ignore[arg-type]
            app_home=sealed_final.app_home,
            database_path=sealed_final.database_path,
            database_identity=sealed_final.database_identity,
            seal_digest=sealed_final.seal_digest,
        )
        for forged in (forged_pin, forged_final):
            with self.subTest(forged_type=type(forged).__name__):
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
                    SQLiteMemoryProviderDatabaseController(binding=forged)
                self._assert_sanitized(raised.exception)

        for mutate in (
            lambda binding: object.__setattr__(
                binding.preflight_binding,
                "provider_plugin_id",
                _OTHER_PLUGIN_ID,
            ),
            lambda binding: object.__setattr__(
                binding,
                "database_path",
                plugin_database_path(self.home, plugin_id=_OTHER_PLUGIN_ID),
            ),
            lambda binding: object.__setattr__(
                binding,
                "seal_digest",
                "sha256:" + ("f" * 64),
            ),
        ):
            with self.subTest(mutate=mutate):
                fresh = seal_existing_memory_active_generation_pin_database(
                    app_home=self.home,
                    binding=self._pin_binding(),
                )
                mutate(fresh)
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
                    SQLiteMemoryProviderDatabaseController(binding=fresh)
                self._assert_sanitized(raised.exception)

    def test_controller_mechanically_exposes_read_only_known_read(self) -> None:
        self._create_database()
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
                ("personal", "generation-1", "sha256:" + ("a" * 64)),
            )
        finally:
            connection.close()

        sealed = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._pin_binding(),
        )
        controller = SQLiteMemoryProviderDatabaseController(binding=sealed)
        self.assertIs(controller.mode, MemoryProviderDatabaseMode.READ)
        retained = []

        def read(database):
            retained.append(database)
            return database.fetch_one(
                """
                SELECT generation_pin, vector_space_digest
                FROM active_generations
                WHERE scope_id = ?
                """.strip(),
                ("personal",),
            )

        self.assertEqual(
            controller.with_transaction(read),
            ("generation-1", "sha256:" + ("a" * 64)),
        )
        snapshot = controller.freeze_and_revoke()
        self.assertEqual(len(snapshot.sessions), 1)
        self.assertEqual(snapshot.sessions[0].ordinal, 1)
        self.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseMode.READ)
        self.assertIs(
            snapshot.sessions[0].outcome,
            MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
        )
        self.assertFalse(snapshot.outcome_unknown)

        with self.assertRaises(MemoryProviderDatabaseUnavailable) as retained_use:
            retained[0].fetch_one("SELECT scope_id FROM active_generations")
        self._assert_sanitized(retained_use.exception)

    def test_pin_controller_cannot_write_or_read_managed_ledger(self) -> None:
        self._create_database()
        sealed = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._pin_binding(),
        )

        for work in (
            lambda database: database.execute(
                "INSERT INTO active_generations VALUES (?, ?, ?)",
                ("personal", "generation-1", "sha256:" + ("a" * 64)),
            ),
            lambda database: database.fetch_one(f"SELECT sequence FROM {PLUGIN_MIGRATION_TABLE}"),
            lambda database: database.fetch_one("PRAGMA database_list"),
        ):
            with self.subTest(work=work):
                controller = SQLiteMemoryProviderDatabaseController(binding=sealed)
                with self.assertRaises(MemoryProviderDatabaseUnavailable) as denied:
                    controller.with_transaction(work)
                self._assert_sanitized(denied.exception)
                snapshot = controller.freeze_and_revoke()
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                )

    def test_pin_seal_rejects_migration_ledger_drift_and_other_plugin_database(self) -> None:
        self._create_database()
        other_migration = self._create_database(plugin_id=_OTHER_PLUGIN_ID)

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
                binding=self._pin_binding(),
            )
        self._assert_sanitized(drifted.exception)

        other = seal_existing_memory_active_generation_pin_database(
            app_home=self.home,
            binding=self._pin_binding(
                plugin_id=_OTHER_PLUGIN_ID,
                migration=other_migration,
            ),
        )
        self.assertEqual(other.preflight_binding.provider_plugin_id, _OTHER_PLUGIN_ID)
        self.assertNotEqual(
            other.database_path,
            plugin_database_path(self.home, plugin_id=_PLUGIN_ID),
        )


if __name__ == "__main__":
    unittest.main()
