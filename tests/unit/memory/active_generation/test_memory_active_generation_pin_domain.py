from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MEMORY_ACTIVE_GENERATION_PIN_FACET_ID,
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryActiveGenerationPinDatabaseBindingValidationError,
    memory_active_generation_pin_database_binding_seal_digest,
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
    MemoryProviderDatabaseMode,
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


class _BindingSubclass(MemoryActiveGenerationPinDatabaseBinding):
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


def _binding(
    capability_name: str = MEMORY_RECALL_CAPABILITY_NAME,
) -> MemoryActiveGenerationPinDatabaseBinding:
    return seal_memory_active_generation_pin_database_binding(**_binding_kwargs(capability_name))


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

    def test_binding_is_a_distinct_literal_read_only_preflight_identity(self) -> None:
        for capability_name in (
            MEMORY_OBSERVE_CAPABILITY_NAME,
            MEMORY_RECALL_CAPABILITY_NAME,
        ):
            with self.subTest(capability_name=capability_name):
                binding = _binding(capability_name)
                self.assertEqual(
                    binding.facet_id,
                    "memory.active_generation_pin.v1",
                )
                self.assertEqual(binding.facet_id, MEMORY_ACTIVE_GENERATION_PIN_FACET_ID)
                self.assertIs(binding.mode, MemoryProviderDatabaseMode.READ)
                self.assertEqual(binding.capability_name, capability_name)
                self.assertFalse(hasattr(binding, "operation_binding_digest"))
                self.assertFalse(hasattr(binding, "authority_scope_digest"))

        with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
            _binding(MEMORY_REVECTORIZE_CAPABILITY_NAME)

    def test_binding_is_host_only_frozen_repr_hidden_and_path_free(self) -> None:
        binding = _binding()
        self.assertEqual(
            tuple(field.name for field in dataclasses.fields(binding)),
            (
                "facet_id",
                "mode",
                "caller_plugin_id",
                "caller_activated_manifest_digest",
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "plugin_version",
                "provider_activated_manifest_digest",
                "provider_runtime_artifact_revision",
                "activation_event_id",
                "participant_ordinal",
                "participant_required",
                "memory_scope_digest",
                "recipient_digest",
                "downstream_flow_digest",
                "policy_digest",
                "limits_digest",
                "operation_nonce",
                "migrations",
                "seal_digest",
            ),
        )
        self.assertFalse(hasattr(binding, "__dict__"))
        self.assertEqual(repr(binding), "<Memory active-generation pin database binding>")
        self.assertNotIn("fixture", repr(binding))
        self.assertFalse(
            any(
                isinstance(getattr(binding, field.name), Path)
                for field in dataclasses.fields(binding)
            )
        )
        with self.assertRaises(TypeError):
            MemoryActiveGenerationPinDatabaseBinding()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            binding.provider_id = "other.memory.provider"  # type: ignore[misc]

    def test_seal_is_recomputable_and_covers_every_preflight_identity(self) -> None:
        binding = _binding()
        self.assertIs(revalidate_memory_active_generation_pin_database_binding(binding), binding)
        self.assertEqual(
            memory_active_generation_pin_database_binding_seal_digest(binding),
            binding.seal_digest,
        )
        self.assertNotEqual(
            _binding(MEMORY_OBSERVE_CAPABILITY_NAME).seal_digest,
            binding.seal_digest,
        )

        mutations = {
            "caller_plugin_id": "ai.branespace.agent.changed",
            "caller_activated_manifest_digest": "sha256:" + ("a" * 64),
            "provider_id": "fixture.memory.changed",
            "provider_plugin_id": "ai.branespace.memory.changed",
            "plugin_version": "0.1.1",
            "provider_activated_manifest_digest": "sha256:" + ("b" * 64),
            "provider_runtime_artifact_revision": "sha256:" + ("c" * 64),
            "activation_event_id": "123e4567-e89b-42d3-a456-426614174002",
            "participant_ordinal": 8,
            "participant_required": False,
            "memory_scope_digest": "sha256:" + ("a" * 64),
            "recipient_digest": "sha256:" + ("b" * 64),
            "downstream_flow_digest": "sha256:" + ("c" * 64),
            "policy_digest": "sha256:" + ("d" * 64),
            "limits_digest": "sha256:" + ("e" * 64),
            "operation_nonce": "123e4567-e89b-42d3-a456-426614174003",
        }
        for field_name, changed in mutations.items():
            with self.subTest(field_name=field_name):
                kwargs = _binding_kwargs()
                kwargs[field_name] = changed
                self.assertNotEqual(
                    seal_memory_active_generation_pin_database_binding(**kwargs).seal_digest,
                    binding.seal_digest,
                )

        kwargs = _binding_kwargs()
        migrations = (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0002_memory.sql",
                checksum="a" * 64,
            ),
            kwargs["migrations"][0],  # type: ignore[index]
        )
        kwargs["migrations"] = migrations
        ordered = seal_memory_active_generation_pin_database_binding(**kwargs)
        kwargs["migrations"] = tuple(reversed(migrations))
        reversed_order = seal_memory_active_generation_pin_database_binding(**kwargs)
        self.assertNotEqual(ordered.seal_digest, reversed_order.seal_digest)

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

    def test_structural_or_seal_tampering_fails_revalidation(self) -> None:
        mutators = (
            lambda value: object.__setattr__(
                value,
                "mode",
                MemoryProviderDatabaseMode.WRITE,
            ),
            lambda value: object.__setattr__(value, "provider_id", "other.memory.provider"),
            lambda value: object.__setattr__(value, "operation_nonce", _ACTIVATION_EVENT_ID),
            lambda value: object.__setattr__(
                value,
                "seal_digest",
                "sha256:" + ("f" * 64),
            ),
            lambda value: object.__setattr__(value.migrations[0], "checksum", "e" * 64),
        )
        for mutate in mutators:
            with self.subTest(mutate=mutate):
                binding = _binding()
                mutate(binding)
                with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
                    revalidate_memory_active_generation_pin_database_binding(binding)

        incomplete = object.__new__(MemoryActiveGenerationPinDatabaseBinding)
        with self.assertRaisesRegex(
            MemoryActiveGenerationPinDatabaseBindingValidationError,
            "shape is invalid",
        ):
            revalidate_memory_active_generation_pin_database_binding(incomplete)

        subclass = object.__new__(_BindingSubclass)
        with self.assertRaises(MemoryActiveGenerationPinDatabaseBindingValidationError):
            revalidate_memory_active_generation_pin_database_binding(subclass)


if __name__ == "__main__":
    unittest.main()
