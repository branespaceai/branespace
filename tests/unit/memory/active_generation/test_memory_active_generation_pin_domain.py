from __future__ import annotations

import unittest

from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBindingValidationError,
    revalidate_memory_active_generation_pin_database_binding,
    seal_memory_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
)

_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_OPERATION_NONCE = "123e4567-e89b-42d3-a456-426614174001"
_MIGRATION_CHECKSUM = "4" * 64
_PROFILE_DIGESTS = tuple("sha256:" + (value * 64) for value in "56789")


class _StringSubclass(str):
    pass


def _contract(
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
        "caller_plugin_id": "ai.branespace.agent.fixture",
        "caller_activated_manifest_digest": _CALLER_MANIFEST_DIGEST,
        "provider_id": "fixture.memory.provider",
        "provider_plugin_id": "ai.branespace.memory.fixture",
        **_contract(capability_name),
        "plugin_version": "0.1.0",
        "provider_activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
        "provider_runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "activation_event_id": _ACTIVATION_EVENT_ID,
        "participant_ordinal": 7,
        "participant_required": True,
        "memory_scope_digest": _PROFILE_DIGESTS[0],
        "recipient_digest": _PROFILE_DIGESTS[1],
        "downstream_flow_digest": _PROFILE_DIGESTS[2],
        "policy_digest": _PROFILE_DIGESTS[3],
        "limits_digest": _PROFILE_DIGESTS[4],
        "operation_nonce": _OPERATION_NONCE,
        "migrations": (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0001_memory.sql",
                checksum=_MIGRATION_CHECKSUM,
            ),
        ),
    }


class MemoryActiveGenerationPinDatabaseDomainTests(unittest.TestCase):
    def test_absent_plugin_migrations_are_sealed_without_losing_identity(self):
        kwargs = _binding_kwargs()
        original = seal_memory_active_generation_pin_database_binding(**kwargs)
        kwargs["migrations"] = ()
        selected = seal_memory_active_generation_pin_database_binding(**kwargs)
        self.assertEqual(selected.migrations, ())
        self.assertNotEqual(selected.seal_digest, original.seal_digest)
        self.assertIs(revalidate_memory_active_generation_pin_database_binding(selected), selected)
        object.__setattr__(selected, "migrations", original.migrations)
        with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
            revalidate_memory_active_generation_pin_database_binding(selected)

    def test_contract_tuple_and_all_scalar_inputs_fail_closed(self) -> None:
        valid_contract = _contract()
        invalid_contract_values = {
            "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "contract_steward_plugin_id": "ai.branespace.core.other",
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
        for field_name, invalid_value in invalid_contract_values.items():
            with self.subTest(field_name=field_name):
                kwargs = _binding_kwargs()
                kwargs.update(valid_contract)
                kwargs[field_name] = invalid_value
                with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
                    seal_memory_active_generation_pin_database_binding(**kwargs)

        invalid_fields = (
            ("caller_plugin_id", "AI.branespace.agent.fixture"),
            ("provider_id", "fixture.memory.provider "),
            ("provider_plugin_id", "ai.branespace.memory.fixture "),
            ("plugin_version", "v0.1.0"),
            ("caller_activated_manifest_digest", "1" * 64),
            ("provider_activated_manifest_digest", None),
            ("provider_runtime_artifact_revision", "sha256:" + ("A" * 64)),
            ("activation_event_id", _ACTIVATION_EVENT_ID.upper()),
            ("participant_ordinal", -1),
            ("participant_ordinal", 64),
            ("participant_required", 1),
            ("memory_scope_digest", "sha256:" + ("A" * 64)),
            ("operation_nonce", _OPERATION_NONCE.upper()),
            ("migrations", []),
        )
        for field_name, invalid_value in invalid_fields:
            with self.subTest(field_name=field_name, invalid_value=invalid_value):
                kwargs = _binding_kwargs()
                kwargs[field_name] = invalid_value
                with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
                    seal_memory_active_generation_pin_database_binding(**kwargs)

        for field_name, value in _binding_kwargs().items():
            if type(value) is not str:
                continue
            with self.subTest(field_name=field_name, case="string subclass"):
                kwargs = _binding_kwargs()
                kwargs[field_name] = _StringSubclass(value)
                with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
                    seal_memory_active_generation_pin_database_binding(**kwargs)


if __name__ == "__main__":
    unittest.main()
