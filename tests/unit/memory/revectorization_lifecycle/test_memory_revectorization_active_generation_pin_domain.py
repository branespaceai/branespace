from __future__ import annotations

import unittest

from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError,
    MemoryRevectorizationStartPinReadPurpose,
    revalidate_memory_revectorization_active_generation_pin_database_binding,
    seal_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
)

_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_MEMORY_SCOPE_DIGEST = "sha256:" + ("3" * 64)
_OPERATION_NONCE = "123e4567-e89b-42d3-a456-426614174001"
_MIGRATION_CHECKSUM = "5" * 64


def _start_purpose() -> MemoryRevectorizationStartPinReadPurpose:
    return MemoryRevectorizationStartPinReadPurpose()


def _binding_kwargs(
    *,
    read_purpose: object | None = None,
) -> dict[str, object]:
    return {
        "provider_id": "fixture.memory.revectorize",
        "provider_plugin_id": "ai.branespace.memory.fixture",
        "capability_name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
        "contract_steward_plugin_id": (MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID),
        "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
        "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
        "plugin_version": "0.1.0",
        "provider_activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
        "provider_runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "activation_event_id": _ACTIVATION_EVENT_ID,
        "memory_scope_digest": _MEMORY_SCOPE_DIGEST,
        "operation_nonce": _OPERATION_NONCE,
        "read_purpose": _start_purpose() if read_purpose is None else read_purpose,
        "migrations": (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0001_memory.sql",
                checksum=_MIGRATION_CHECKSUM,
            ),
        ),
    }


class MemoryRevectorizationActiveGenerationPinDomainTests(unittest.TestCase):
    def test_absent_plugin_migrations_are_sealed_without_losing_identity(self):
        kwargs = _binding_kwargs()
        original = seal_memory_revectorization_active_generation_pin_database_binding(**kwargs)
        kwargs["migrations"] = ()
        selected = seal_memory_revectorization_active_generation_pin_database_binding(**kwargs)
        self.assertEqual(selected.migrations, ())
        self.assertNotEqual(selected.seal_digest, original.seal_digest)
        self.assertIs(
            revalidate_memory_revectorization_active_generation_pin_database_binding(selected),
            selected,
        )
        object.__setattr__(selected, "migrations", original.migrations)
        with self.assertRaises(
            MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
        ):
            revalidate_memory_revectorization_active_generation_pin_database_binding(selected)


if __name__ == "__main__":
    unittest.main()
