from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MEMORY_ACTIVE_GENERATION_PIN_FACET_ID,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError,
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
    memory_revectorization_active_generation_pin_database_binding_seal_digest,
    revalidate_memory_revectorization_active_generation_pin_database_binding,
    seal_memory_revectorization_active_generation_pin_database_binding,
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

_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_ACTIVATION_EVENT_ID = "123e4567-e89b-42d3-a456-426614174000"
_MEMORY_SCOPE_DIGEST = "sha256:" + ("3" * 64)
_OPERATION_NONCE = "123e4567-e89b-42d3-a456-426614174001"
_JOB_ID = "123e4567-e89b-42d3-a456-426614174002"
_JOB_AUTHORIZATION_DIGEST = "sha256:" + ("4" * 64)
_ACQUISITION_GENERATION = 7
_MIGRATION_CHECKSUM = "5" * 64


class _StringSubclass(str):
    pass


class _IntSubclass(int):
    pass


class _BindingSubclass(MemoryRevectorizationActiveGenerationPinDatabaseBinding):
    pass


def _start_purpose() -> MemoryRevectorizationStartPinReadPurpose:
    return MemoryRevectorizationStartPinReadPurpose()


def _acquisition_purpose(
    *,
    job_id: str = _JOB_ID,
    job_authorization_digest: str = _JOB_AUTHORIZATION_DIGEST,
    acquisition_generation: int = _ACQUISITION_GENERATION,
) -> MemoryRevectorizationProviderContextPinReadPurpose:
    return MemoryRevectorizationProviderContextPinReadPurpose(
        job_id=job_id,
        job_authorization_digest=job_authorization_digest,
        acquisition_generation=acquisition_generation,
    )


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


def _binding(
    *,
    read_purpose: object | None = None,
) -> MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    return seal_memory_revectorization_active_generation_pin_database_binding(
        **_binding_kwargs(read_purpose=read_purpose)  # type: ignore[arg-type]
    )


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

    def test_binding_is_a_distinct_literal_read_only_revectorization_shape(self) -> None:
        start_purpose = _start_purpose()
        start = _binding(read_purpose=start_purpose)
        acquisition_purpose = _acquisition_purpose()
        acquisition = _binding(read_purpose=acquisition_purpose)

        self.assertEqual(
            tuple(field.name for field in dataclasses.fields(start)),
            (
                "facet_id",
                "mode",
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
                "memory_scope_digest",
                "operation_nonce",
                "read_purpose",
                "migrations",
                "seal_digest",
            ),
        )
        self.assertEqual(start.facet_id, MEMORY_ACTIVE_GENERATION_PIN_FACET_ID)
        self.assertIs(start.mode, MemoryProviderDatabaseMode.READ)
        self.assertEqual(start.capability_name, MEMORY_REVECTORIZE_CAPABILITY_NAME)
        self.assertIs(type(start.read_purpose), MemoryRevectorizationStartPinReadPurpose)
        self.assertIsNot(start.read_purpose, start_purpose)
        self.assertEqual(start.read_purpose, start_purpose)
        self.assertIs(
            type(acquisition.read_purpose),
            MemoryRevectorizationProviderContextPinReadPurpose,
        )
        self.assertIsNot(acquisition.read_purpose, acquisition_purpose)
        self.assertEqual(acquisition.read_purpose, acquisition_purpose)
        self.assertEqual(tuple(dataclasses.fields(start.read_purpose)), ())
        self.assertEqual(
            tuple(field.name for field in dataclasses.fields(acquisition.read_purpose)),
            ("job_id", "job_authorization_digest", "acquisition_generation"),
        )

        forbidden_fields = {
            "caller_plugin_id",
            "caller_activated_manifest_digest",
            "participant_ordinal",
            "participant_required",
            "recipient_digest",
            "downstream_flow_digest",
            "policy_digest",
            "limits_digest",
            "operation_binding_digest",
            "authority_scope_digest",
            "generation_pin",
        }
        self.assertEqual(
            forbidden_fields & {field.name for field in dataclasses.fields(start)},
            set(),
        )
        self.assertNotEqual(start.seal_digest, acquisition.seal_digest)

    def test_values_are_host_only_frozen_repr_hidden_and_path_free(self) -> None:
        binding = _binding(read_purpose=_acquisition_purpose())

        self.assertFalse(hasattr(binding, "__dict__"))
        self.assertEqual(
            repr(binding),
            "<Memory revectorization active-generation pin database binding>",
        )
        self.assertNotIn(_JOB_ID, repr(binding))
        self.assertNotIn(_JOB_AUTHORIZATION_DIGEST, repr(binding))
        self.assertEqual(
            repr(binding.read_purpose),
            "<Memory revectorization provider-context pin-read purpose>",
        )
        self.assertNotIn(_JOB_ID, repr(binding.read_purpose))
        self.assertNotIn(str(_ACQUISITION_GENERATION), repr(binding.read_purpose))
        self.assertFalse(
            any(
                isinstance(getattr(binding, field.name), Path)
                for field in dataclasses.fields(binding)
            )
        )
        with self.assertRaises(TypeError):
            MemoryRevectorizationActiveGenerationPinDatabaseBinding()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            binding.provider_id = "other.memory.provider"  # type: ignore[misc]

    def test_seal_is_recomputable_and_covers_every_identity_and_purpose(self) -> None:
        binding = _binding()

        self.assertIs(
            revalidate_memory_revectorization_active_generation_pin_database_binding(binding),
            binding,
        )
        self.assertEqual(
            memory_revectorization_active_generation_pin_database_binding_seal_digest(binding),
            binding.seal_digest,
        )

        mutations = {
            "provider_id": "fixture.memory.changed",
            "provider_plugin_id": "ai.branespace.memory.changed",
            "plugin_version": "0.1.1",
            "provider_activated_manifest_digest": "sha256:" + ("a" * 64),
            "provider_runtime_artifact_revision": "sha256:" + ("b" * 64),
            "activation_event_id": "123e4567-e89b-42d3-a456-426614174003",
            "memory_scope_digest": "sha256:" + ("c" * 64),
            "operation_nonce": "123e4567-e89b-42d3-a456-426614174004",
        }
        for field_name, changed in mutations.items():
            with self.subTest(field_name=field_name):
                kwargs = _binding_kwargs()
                kwargs[field_name] = changed
                changed_binding = (
                    seal_memory_revectorization_active_generation_pin_database_binding(
                        **kwargs  # type: ignore[arg-type]
                    )
                )
                self.assertNotEqual(changed_binding.seal_digest, binding.seal_digest)

        acquisition = _binding(read_purpose=_acquisition_purpose())
        changed_job = _binding(
            read_purpose=_acquisition_purpose(job_id="123e4567-e89b-42d3-a456-426614174005")
        )
        changed_authorization = _binding(
            read_purpose=_acquisition_purpose(job_authorization_digest="sha256:" + ("d" * 64))
        )
        changed_acquisition_generation = _binding(
            read_purpose=_acquisition_purpose(acquisition_generation=_ACQUISITION_GENERATION + 1)
        )
        self.assertNotEqual(acquisition.seal_digest, changed_job.seal_digest)
        self.assertNotEqual(acquisition.seal_digest, changed_authorization.seal_digest)
        self.assertNotEqual(
            acquisition.seal_digest,
            changed_acquisition_generation.seal_digest,
        )

        kwargs = _binding_kwargs()
        migrations = (
            MemoryProviderDatabaseMigration(
                migration_path="migrations/0002_memory.sql",
                checksum="e" * 64,
            ),
            kwargs["migrations"][0],  # type: ignore[index]
        )
        kwargs["migrations"] = migrations
        ordered = seal_memory_revectorization_active_generation_pin_database_binding(
            **kwargs  # type: ignore[arg-type]
        )
        kwargs["migrations"] = tuple(reversed(migrations))
        reversed_order = seal_memory_revectorization_active_generation_pin_database_binding(
            **kwargs  # type: ignore[arg-type]
        )
        self.assertNotEqual(ordered.seal_digest, reversed_order.seal_digest)

    def test_only_exact_revectorization_contract_and_scalar_types_are_admitted(
        self,
    ) -> None:
        invalid_contract_values = {
            "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "contract_steward_plugin_id": "ai.branespace.core.other",
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
        for field_name, invalid_value in invalid_contract_values.items():
            with self.subTest(contract_field=field_name):
                kwargs = _binding_kwargs()
                kwargs[field_name] = invalid_value
                with self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ):
                    seal_memory_revectorization_active_generation_pin_database_binding(
                        **kwargs  # type: ignore[arg-type]
                    )

        for contract in (
            {
                "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
                "contract_steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
            },
            {
                "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
                "contract_steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                "contract_id": MEMORY_RECALL_CONTRACT_ID,
                "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
            },
        ):
            with self.subTest(capability_name=contract["capability_name"]):
                kwargs = _binding_kwargs()
                kwargs.update(contract)
                with self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ):
                    seal_memory_revectorization_active_generation_pin_database_binding(
                        **kwargs  # type: ignore[arg-type]
                    )

        invalid_fields = (
            ("provider_id", "Fixture.memory.provider"),
            ("provider_plugin_id", "ai.branespace.memory.fixture "),
            ("plugin_version", "v0.1.0"),
            ("provider_activated_manifest_digest", "1" * 64),
            ("provider_runtime_artifact_revision", None),
            ("activation_event_id", _ACTIVATION_EVENT_ID.upper()),
            ("memory_scope_digest", "sha256:" + ("A" * 64)),
            ("operation_nonce", _OPERATION_NONCE.upper()),
            ("read_purpose", object()),
            ("migrations", []),
        )
        for field_name, invalid_value in invalid_fields:
            with self.subTest(field_name=field_name):
                kwargs = _binding_kwargs()
                kwargs[field_name] = invalid_value
                with self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ):
                    seal_memory_revectorization_active_generation_pin_database_binding(
                        **kwargs  # type: ignore[arg-type]
                    )

        for field_name, value in _binding_kwargs().items():
            if type(value) is not str:
                continue
            with self.subTest(field_name=field_name, case="string subclass"):
                kwargs = _binding_kwargs()
                kwargs[field_name] = _StringSubclass(value)
                with self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ):
                    seal_memory_revectorization_active_generation_pin_database_binding(
                        **kwargs  # type: ignore[arg-type]
                    )

        for job_id, authorization_digest in (
            (_JOB_ID.upper(), _JOB_AUTHORIZATION_DIGEST),
            (_JOB_ID, "sha256:" + ("A" * 64)),
            (_StringSubclass(_JOB_ID), _JOB_AUTHORIZATION_DIGEST),
            (_JOB_ID, _StringSubclass(_JOB_AUTHORIZATION_DIGEST)),
        ):
            with (
                self.subTest(
                    job_id=job_id,
                    authorization_digest=authorization_digest,
                ),
                self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ),
            ):
                _acquisition_purpose(
                    job_id=job_id,
                    job_authorization_digest=authorization_digest,
                )

        for invalid_generation in (True, False, -1, 1.0, _IntSubclass(1)):
            with (
                self.subTest(acquisition_generation=invalid_generation),
                self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ),
            ):
                _acquisition_purpose(
                    acquisition_generation=invalid_generation,  # type: ignore[arg-type]
                )

        self.assertEqual(
            _acquisition_purpose(acquisition_generation=0).acquisition_generation,
            0,
        )

    def test_structural_nested_or_seal_tampering_fails_revalidation(self) -> None:
        mutators = (
            lambda value: object.__setattr__(
                value,
                "mode",
                MemoryProviderDatabaseMode.WRITE,
            ),
            lambda value: object.__setattr__(
                value,
                "provider_id",
                "other.memory.provider",
            ),
            lambda value: object.__setattr__(
                value,
                "read_purpose",
                _start_purpose(),
            ),
            lambda value: object.__setattr__(
                value.read_purpose,
                "job_id",
                "123e4567-e89b-42d3-a456-426614174006",
            ),
            lambda value: object.__setattr__(
                value.read_purpose,
                "acquisition_generation",
                _ACQUISITION_GENERATION + 1,
            ),
            lambda value: object.__setattr__(
                value,
                "seal_digest",
                "sha256:" + ("f" * 64),
            ),
            lambda value: object.__setattr__(value.migrations[0], "checksum", "e" * 64),
        )
        for mutate in mutators:
            with self.subTest(mutate=mutate):
                binding = _binding(read_purpose=_acquisition_purpose())
                mutate(binding)
                with self.assertRaises(
                    MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
                ):
                    revalidate_memory_revectorization_active_generation_pin_database_binding(
                        binding
                    )

        incomplete = object.__new__(MemoryRevectorizationActiveGenerationPinDatabaseBinding)
        with self.assertRaisesRegex(
            MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError,
            "shape is invalid",
        ):
            revalidate_memory_revectorization_active_generation_pin_database_binding(incomplete)

        subclass = object.__new__(_BindingSubclass)
        with self.assertRaises(
            MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError
        ):
            revalidate_memory_revectorization_active_generation_pin_database_binding(subclass)


if __name__ == "__main__":
    unittest.main()
