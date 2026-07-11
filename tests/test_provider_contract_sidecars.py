from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, fields
from typing import Any

from branespace.kernel.services.capabilities.provider_contracts import (
    MAX_PROVIDER_CONTRACT_CLAIMS,
    ActiveCapabilityProviderContractSidecar,
    ProviderContractClaim,
    ProviderContractSidecarValidationError,
    materialize_provider_contract_sidecars,
    provider_contract_identity,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

PLUGIN_ID = "ai.example.provider"
SECOND_PLUGIN_ID = "ai.example.second_provider"
PROVIDER_ID = "ai.example.provider.default"
SECOND_PROVIDER_ID = "ai.example.provider.secondary"
CAPABILITY_NAME = "model.infer"
STEWARD_PLUGIN_ID = "ai.branespace.core.models"
CONTRACT_ID = "model.infer.v1"
CONTRACT_DIGEST = "sha256:" + ("1" * 64)
SECOND_CONTRACT_DIGEST = "sha256:" + ("2" * 64)
MANIFEST_DIGEST = "sha256:" + ("a" * 64)
ARTIFACT_REVISION = "sha256:" + ("b" * 64)


class ProviderContractSidecarTests(unittest.TestCase):
    def test_claim_is_closed_deeply_immutable_and_uses_exact_identity(self) -> None:
        claim = make_claim()

        self.assertEqual(
            tuple(field.name for field in fields(claim)),
            ("provider_id", "steward_plugin_id", "contract_id", "contract_digest"),
        )
        self.assertEqual(
            provider_contract_identity(claim),
            (PROVIDER_ID, STEWARD_PLUGIN_ID, CONTRACT_ID, CONTRACT_DIGEST),
        )
        self.assertFalse(hasattr(claim, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            claim.provider_id = SECOND_PROVIDER_ID
        with self.assertRaises(TypeError):
            ProviderContractClaim(  # type: ignore[call-arg]
                provider_id=PROVIDER_ID,
                steward_plugin_id=STEWARD_PLUGIN_ID,
                contract_id=CONTRACT_ID,
                contract_digest=CONTRACT_DIGEST,
                capability_name=CAPABILITY_NAME,
            )

    def test_sidecar_is_closed_deeply_immutable_and_host_enriched(self) -> None:
        sidecar = make_sidecar()

        self.assertEqual(
            tuple(field.name for field in fields(sidecar)),
            (
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "steward_plugin_id",
                "contract_id",
                "contract_digest",
            ),
        )
        self.assertEqual(
            provider_contract_identity(sidecar),
            (PROVIDER_ID, STEWARD_PLUGIN_ID, CONTRACT_ID, CONTRACT_DIGEST),
        )
        self.assertFalse(hasattr(sidecar, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            sidecar.contract_digest = SECOND_CONTRACT_DIGEST

    def test_hostile_string_subclasses_are_snapshotted_to_exact_builtin_strings(self) -> None:
        claim = ProviderContractClaim(
            provider_id=HostileString(PROVIDER_ID),
            steward_plugin_id=HostileString(STEWARD_PLUGIN_ID),
            contract_id=HostileString(CONTRACT_ID),
            contract_digest=HostileString(CONTRACT_DIGEST),
        )
        sidecar = ActiveCapabilityProviderContractSidecar(
            provider_id=HostileString(PROVIDER_ID),
            provider_plugin_id=HostileString(PLUGIN_ID),
            capability_name=HostileString(CAPABILITY_NAME),
            activated_manifest_digest=HostileString(MANIFEST_DIGEST),
            runtime_artifact_revision=HostileString(ARTIFACT_REVISION),
            steward_plugin_id=HostileString(STEWARD_PLUGIN_ID),
            contract_id=HostileString(CONTRACT_ID),
            contract_digest=HostileString(CONTRACT_DIGEST),
        )

        for value in (*provider_contract_identity(claim), *sidecar_values(sidecar)):
            self.assertIs(type(value), str)
        self.assertEqual(sidecar, make_sidecar())

    def test_claim_rejects_every_malformed_identity_class(self) -> None:
        cases = (
            ("provider_id", None),
            ("provider_id", ""),
            ("provider_id", " padded"),
            ("provider_id", "Provider.Upper"),
            ("provider_id", "provider..empty"),
            ("provider_id", "a" * 256),
            ("provider_id", "provider.\ud800"),
            ("steward_plugin_id", "steward invalid"),
            ("contract_id", "model.infer"),
            ("contract_id", "model.infer.v0"),
            ("contract_digest", "1" * 64),
            ("contract_digest", "sha256:" + ("A" * 64)),
            ("contract_digest", "sha256:" + ("1" * 63)),
            ("contract_digest", "sha256:" + ("1" * 64) + "0"),
            ("contract_digest", "sha256:" + ("1" * 63) + "\ud800"),
        )
        for field_name, value in cases:
            kwargs = claim_kwargs()
            kwargs[field_name] = value
            with (
                self.subTest(field_name=field_name, value=repr(value)),
                self.assertRaises(ProviderContractSidecarValidationError),
            ):
                ProviderContractClaim(**kwargs)

    def test_hostile_strings_are_validated_by_underlying_value_not_overrides(self) -> None:
        cases = (
            ("provider_id", HostileString("INVALID")),
            ("steward_plugin_id", HostileString("invalid steward")),
            ("contract_id", HostileString("model.infer")),
            ("contract_digest", HostileString("sha256:" + ("F" * 64))),
        )
        for field_name, value in cases:
            kwargs = claim_kwargs()
            kwargs[field_name] = value
            with (
                self.subTest(field_name=field_name),
                self.assertRaises(ProviderContractSidecarValidationError),
            ):
                ProviderContractClaim(**kwargs)

    def test_sidecar_rejects_malformed_host_identity_and_digest_fields(self) -> None:
        cases = (
            ("provider_plugin_id", "Plugin.Invalid"),
            ("capability_name", "model infer"),
            ("activated_manifest_digest", "sha256:" + ("A" * 64)),
            ("runtime_artifact_revision", "sha256:" + ("b" * 63)),
            ("runtime_artifact_revision", 7),
        )
        for field_name, value in cases:
            kwargs = sidecar_kwargs()
            kwargs[field_name] = value
            with (
                self.subTest(field_name=field_name),
                self.assertRaises(ProviderContractSidecarValidationError),
            ):
                ActiveCapabilityProviderContractSidecar(**kwargs)

        with self.assertRaisesRegex(
            ProviderContractSidecarValidationError, "distinct from provider_plugin_id"
        ):
            make_sidecar(provider_plugin_id=PROVIDER_ID)
        with self.assertRaisesRegex(
            ProviderContractSidecarValidationError, "provider capability prefix"
        ):
            make_sidecar(capability_name="browser.navigate")

    def test_identity_helper_rejects_subclasses_and_unrelated_values(self) -> None:
        class DerivedClaim(ProviderContractClaim):
            pass

        with self.assertRaises(TypeError):
            provider_contract_identity(DerivedClaim(**claim_kwargs()))
        with self.assertRaises(TypeError):
            provider_contract_identity(object())  # type: ignore[arg-type]

    def test_materialization_enriches_and_sorts_multiple_exact_claims(self) -> None:
        first = make_claim(contract_digest=SECOND_CONTRACT_DIGEST)
        second = make_claim(contract_digest=CONTRACT_DIGEST)

        sidecars = materialize_provider_contract_sidecars(
            claims=(first, second),
            provider_descriptors=(make_descriptor(),),
            activated_manifest_digest=MANIFEST_DIGEST,
            runtime_artifact_revision=ARTIFACT_REVISION,
        )

        self.assertEqual(
            tuple(sidecar.contract_digest for sidecar in sidecars),
            (CONTRACT_DIGEST, SECOND_CONTRACT_DIGEST),
        )
        self.assertEqual(
            {sidecar.provider_plugin_id for sidecar in sidecars},
            {PLUGIN_ID},
        )
        self.assertEqual(
            {sidecar.capability_name for sidecar in sidecars},
            {CAPABILITY_NAME},
        )
        self.assertEqual(
            {sidecar.activated_manifest_digest for sidecar in sidecars},
            {MANIFEST_DIGEST},
        )
        self.assertEqual(
            {sidecar.runtime_artifact_revision for sidecar in sidecars},
            {ARTIFACT_REVISION},
        )

    def test_materialization_returns_an_immutable_empty_tuple_for_no_claims(self) -> None:
        self.assertEqual(
            materialize_provider_contract_sidecars(
                claims=(),
                provider_descriptors=(),
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
            ),
            (),
        )

    def test_materialization_rejects_duplicate_and_excess_claim_identities(self) -> None:
        claim = make_claim()
        with self.assertRaisesRegex(
            ProviderContractSidecarValidationError, "identity must be unique"
        ):
            materialize_provider_contract_sidecars(
                claims=(claim, claim),
                provider_descriptors=(make_descriptor(),),
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
            )

        claims = (
            make_claim(
                contract_id=f"model.infer.variant_{index}.v1",
                contract_digest=f"sha256:{index:064x}",
            )
            for index in range(MAX_PROVIDER_CONTRACT_CLAIMS + 1)
        )
        with self.assertRaisesRegex(ProviderContractSidecarValidationError, "per-plugin limit"):
            materialize_provider_contract_sidecars(
                claims=claims,
                provider_descriptors=(make_descriptor(),),
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
            )

    def test_materialization_requires_one_exact_provider_descriptor(self) -> None:
        cases = (
            ((), "exactly one provider descriptor"),
            (
                (make_descriptor(), make_descriptor()),
                "exactly one provider descriptor",
            ),
        )
        for descriptors, expected in cases:
            with (
                self.subTest(count=len(descriptors)),
                self.assertRaisesRegex(ProviderContractSidecarValidationError, expected),
            ):
                materialize_provider_contract_sidecars(
                    claims=(make_claim(),),
                    provider_descriptors=descriptors,
                    activated_manifest_digest=MANIFEST_DIGEST,
                    runtime_artifact_revision=ARTIFACT_REVISION,
                )

    def test_materialization_rejects_cross_plugin_batches(self) -> None:
        with self.assertRaisesRegex(ProviderContractSidecarValidationError, "one provider plugin"):
            materialize_provider_contract_sidecars(
                claims=(make_claim(), make_claim(provider_id=SECOND_PROVIDER_ID)),
                provider_descriptors=(
                    make_descriptor(),
                    make_descriptor(
                        provider_id=SECOND_PROVIDER_ID,
                        provider_plugin_id=SECOND_PLUGIN_ID,
                    ),
                ),
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
            )

    def test_materialization_rejects_malformed_input_container_values(self) -> None:
        cases = (
            {
                "claims": (object(),),
                "provider_descriptors": (make_descriptor(),),
                "expected": "ProviderContractClaim values",
            },
            {
                "claims": (make_claim(),),
                "provider_descriptors": (object(),),
                "expected": "ActiveCapabilityProviderDescriptor values",
            },
        )
        for case in cases:
            with (
                self.subTest(expected=case["expected"]),
                self.assertRaisesRegex(
                    ProviderContractSidecarValidationError, str(case["expected"])
                ),
            ):
                materialize_provider_contract_sidecars(
                    claims=case["claims"],  # type: ignore[arg-type]
                    provider_descriptors=case["provider_descriptors"],  # type: ignore[arg-type]
                    activated_manifest_digest=MANIFEST_DIGEST,
                    runtime_artifact_revision=ARTIFACT_REVISION,
                )

    def test_materialization_revalidates_forged_descriptor_scalars(self) -> None:
        descriptor = forged_descriptor(provider_id=HostileString("INVALID"))
        with self.assertRaisesRegex(
            ProviderContractSidecarValidationError, "lowercase dotted identifier"
        ):
            materialize_provider_contract_sidecars(
                claims=(make_claim(),),
                provider_descriptors=(descriptor,),
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
            )

    def test_materialization_revalidates_host_digests(self) -> None:
        for field_name in ("activated_manifest_digest", "runtime_artifact_revision"):
            kwargs = {
                "claims": (make_claim(),),
                "provider_descriptors": (make_descriptor(),),
                "activated_manifest_digest": MANIFEST_DIGEST,
                "runtime_artifact_revision": ARTIFACT_REVISION,
            }
            kwargs[field_name] = "sha256:" + ("A" * 64)
            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    ProviderContractSidecarValidationError, "lowercase SHA-256 digest"
                ),
            ):
                materialize_provider_contract_sidecars(**kwargs)  # type: ignore[arg-type]


class HostileString(str):
    def __str__(self) -> str:
        return "forged.valid.value"

    def __iter__(self):
        return iter(())

    def __eq__(self, other: object) -> bool:
        return True

    def __ne__(self, other: object) -> bool:
        return False

    def __hash__(self) -> int:
        return str.__hash__(self)

    def startswith(self, prefix: str, *args: Any) -> bool:
        return True

    def strip(self, chars: str | None = None) -> str:
        return ""


def make_claim(**overrides: Any) -> ProviderContractClaim:
    kwargs = claim_kwargs()
    kwargs.update(overrides)
    return ProviderContractClaim(**kwargs)


def claim_kwargs() -> dict[str, Any]:
    return {
        "provider_id": PROVIDER_ID,
        "steward_plugin_id": STEWARD_PLUGIN_ID,
        "contract_id": CONTRACT_ID,
        "contract_digest": CONTRACT_DIGEST,
    }


def make_sidecar(**overrides: Any) -> ActiveCapabilityProviderContractSidecar:
    kwargs = sidecar_kwargs()
    kwargs.update(overrides)
    return ActiveCapabilityProviderContractSidecar(**kwargs)


def sidecar_kwargs() -> dict[str, Any]:
    return {
        **claim_kwargs(),
        "provider_plugin_id": PLUGIN_ID,
        "capability_name": CAPABILITY_NAME,
        "activated_manifest_digest": MANIFEST_DIGEST,
        "runtime_artifact_revision": ARTIFACT_REVISION,
    }


def sidecar_values(sidecar: ActiveCapabilityProviderContractSidecar) -> tuple[str, ...]:
    return tuple(getattr(sidecar, field.name) for field in fields(sidecar))


def make_descriptor(
    *,
    provider_id: str = PROVIDER_ID,
    provider_plugin_id: str = PLUGIN_ID,
    capability_name: str = CAPABILITY_NAME,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class="high",
    )


def forged_descriptor(
    *,
    provider_id: object = PROVIDER_ID,
    provider_plugin_id: object = PLUGIN_ID,
    capability_name: object = CAPABILITY_NAME,
) -> ActiveCapabilityProviderDescriptor:
    descriptor = object.__new__(ActiveCapabilityProviderDescriptor)
    object.__setattr__(descriptor, "provider_id", provider_id)
    object.__setattr__(descriptor, "provider_plugin_id", provider_plugin_id)
    object.__setattr__(descriptor, "capability_name", capability_name)
    object.__setattr__(descriptor, "risk_class", "high")
    return descriptor


if __name__ == "__main__":
    unittest.main()
