from __future__ import annotations

import unittest

from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseBindingValidationError,
    MemoryProviderDatabaseMigration,
    memory_provider_database_binding_seal_digest,
    revalidate_memory_provider_database_binding,
    seal_memory_provider_database_binding,
)

_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_OPERATION_BINDING_DIGEST = "sha256:" + ("3" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_MIGRATION_CHECKSUM = "4" * 64


class _StringSubclass(str):
    pass


def _contract_parts(
    capability_name: str = MEMORY_RECALL_CAPABILITY_NAME,
) -> dict[str, str]:
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        return {
            "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
            "contract_steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_RECALL_CONTRACT_ID,
            "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
        }
    if capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
        return {
            "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "contract_steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
    if capability_name == MEMORY_REVECTORIZE_CAPABILITY_NAME:
        return {
            "capability_name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
            "contract_steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
            "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
        }
    raise AssertionError("unsupported test capability")


def _binding_kwargs(
    capability_name: str = MEMORY_RECALL_CAPABILITY_NAME,
) -> dict[str, object]:
    return {
        "provider_id": "fixture.memory.provider",
        "provider_plugin_id": "ai.branespace.memory.fixture",
        **_contract_parts(capability_name),
        "plugin_version": "0.1.0",
        "activated_manifest_digest": _MANIFEST_DIGEST,
        "runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "activation_event_id": _ACTIVATION_EVENT_ID,
        "operation_binding_digest": _OPERATION_BINDING_DIGEST,
        "migrations": (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0001_memory.sql",
                checksum=_MIGRATION_CHECKSUM,
            ),
        ),
    }


def _binding(
    capability_name: str = MEMORY_RECALL_CAPABILITY_NAME,
) -> MemoryProviderDatabaseBinding:
    return seal_memory_provider_database_binding(**_binding_kwargs(capability_name))


class MemoryProviderDatabaseDomainTests(unittest.TestCase):
    def test_absent_plugin_migrations_are_sealed_without_losing_identity(self):
        kwargs = _binding_kwargs()
        original = seal_memory_provider_database_binding(**kwargs)
        kwargs["migrations"] = ()
        selected = seal_memory_provider_database_binding(**kwargs)
        self.assertEqual(selected.migrations, ())
        self.assertNotEqual(selected.seal_digest, original.seal_digest)
        self.assertIs(revalidate_memory_provider_database_binding(selected), selected)
        object.__setattr__(selected, "migrations", original.migrations)
        with self.assertRaises(MemoryProviderDatabaseBindingValidationError):
            revalidate_memory_provider_database_binding(selected)

    def test_accepted_facet_and_contract_package_constants_are_literal(self) -> None:
        self.assertEqual(
            MEMORY_PROVIDER_DATABASE_FACET_ID,
            "memory.provider_database.transaction.v1",
        )
        self.assertEqual(
            MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            "ai.branespace.core.memory",
        )
        self.assertEqual(
            MEMORY_OBSERVE_CONTRACT_DIGEST,
            "sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5",
        )
        self.assertEqual(
            MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            "ai.branespace.core.memory",
        )
        self.assertEqual(
            MEMORY_RECALL_CONTRACT_DIGEST,
            "sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9",
        )

    def test_seal_is_recomputable_and_covers_ordered_migration_identity(self) -> None:
        first = _binding()
        self.assertIs(revalidate_memory_provider_database_binding(first), first)
        self.assertEqual(
            memory_provider_database_binding_seal_digest(first),
            first.seal_digest,
        )
        self.assertEqual(
            first.seal_digest,
            "sha256:5fe0aa748b5529f4c953a623f2c99c911becade4b1be4fdc27e2fdd063454dc0",
        )

        kwargs = _binding_kwargs()
        migrations = (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0002_memory.sql",
                checksum="5" * 64,
            ),
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0001_memory.sql",
                checksum=_MIGRATION_CHECKSUM,
            ),
        )
        kwargs["migrations"] = migrations
        ordered = seal_memory_provider_database_binding(**kwargs)
        kwargs["migrations"] = tuple(reversed(migrations))
        reversed_order = seal_memory_provider_database_binding(**kwargs)

        self.assertEqual(ordered.migrations, migrations)
        self.assertEqual(reversed_order.migrations, tuple(reversed(migrations)))
        self.assertNotEqual(ordered.seal_digest, reversed_order.seal_digest)

    def test_migrations_are_exact_unique_and_canonical(self) -> None:
        for invalid_migrations in ([], (object(),)):
            with self.subTest(invalid_migrations=invalid_migrations):
                kwargs = _binding_kwargs()
                kwargs["migrations"] = invalid_migrations
                with self.assertRaises(MemoryProviderDatabaseBindingValidationError):
                    seal_memory_provider_database_binding(**kwargs)

        migration = MemoryProviderDatabaseMigration(
            migration_path="migrations/0001_memory.sql",
            checksum=_MIGRATION_CHECKSUM,
        )
        kwargs = _binding_kwargs()
        kwargs["migrations"] = (migration, migration)
        with self.assertRaisesRegex(
            MemoryProviderDatabaseBindingValidationError,
            "paths must be unique",
        ):
            seal_memory_provider_database_binding(**kwargs)

        invalid_paths = (
            "/migrations/0001.sql",
            "../migrations/0001.sql",
            "migrations/../0001.sql",
            "migrations//0001.sql",
            "migrations/./0001.sql",
            "migrations\\0001.sql",
            "migrations/0001.txt",
            " migrations/0001.sql",
        )
        for invalid_path in invalid_paths:
            with (
                self.subTest(invalid_path=invalid_path),
                self.assertRaises(MemoryProviderDatabaseBindingValidationError),
            ):
                MemoryProviderDatabaseMigration(
                    migration_path=invalid_path,
                    checksum=_MIGRATION_CHECKSUM,
                )

        for invalid_checksum in (
            "sha256:" + _MIGRATION_CHECKSUM,
            "ABCDEF" + (_MIGRATION_CHECKSUM[6:]),
            _MIGRATION_CHECKSUM[:-1],
            _StringSubclass(_MIGRATION_CHECKSUM),
        ):
            with (
                self.subTest(invalid_checksum=invalid_checksum),
                self.assertRaises(MemoryProviderDatabaseBindingValidationError),
            ):
                MemoryProviderDatabaseMigration(
                    migration_path="migrations/0001.sql",
                    checksum=invalid_checksum,
                )

    def test_valid_structural_tampering_changes_recomputed_digest_but_not_seal(self) -> None:
        binding = _binding()
        original_seal = binding.seal_digest
        object.__setattr__(binding, "provider_id", "other.memory.provider")
        recomputed = memory_provider_database_binding_seal_digest(binding)

        self.assertNotEqual(recomputed, original_seal)
        self.assertEqual(binding.seal_digest, original_seal)
        with self.assertRaisesRegex(
            MemoryProviderDatabaseBindingValidationError,
            "seal is invalid",
        ):
            revalidate_memory_provider_database_binding(binding)


if __name__ == "__main__":
    unittest.main()
