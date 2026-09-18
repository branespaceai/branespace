from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.kernel.domain.capabilities import contract_manifests
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    CAPABILITY_MISMATCH,
    CAPABILITY_SCHEMA_IDENTITY_CONFLICT,
    CAPABILITY_SEMANTIC_PROFILE_IDENTITY_CONFLICT,
    CONTRACT_DIGEST_MISMATCH,
    MISSING_CONTRACT,
    SCHEMA_IDENTITY_CONFLICT,
    SEMANTIC_PROFILE_IDENTITY_CONFLICT,
    CapabilityContractCatalogError,
    CapabilityContractCatalogLimitError,
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.support.capabilities.capability_contract_fixture import (
    valid_package_value,
    valid_reference,
)


class DeclaredCapabilityContractCatalogTests(unittest.TestCase):
    def test_catalog_normalizes_each_component_once_and_revalidates_each_observation(self) -> None:
        steward = source_record(
            "ai.branespace.fixture.contracts", contracts=[valid_package_value()]
        )
        with patch.object(
            contract_manifests,
            "normalize_capability_contract_schema",
            wraps=contract_manifests.normalize_capability_contract_schema,
        ) as normalize:
            first = DeclaredCapabilityContractCatalog.from_source_records([steward])
            self.assertEqual(normalize.call_count, 2)
            second = DeclaredCapabilityContractCatalog.from_source_records([steward])
            self.assertEqual(normalize.call_count, 4)
        self.assertEqual(first.packages(), second.packages())
        package = first.packages()[0]
        self.assertEqual(
            (
                package.semantic_profile_digest,
                package.request_schema_digest,
                package.response_schema_digest,
                package.contract_digest,
            ),
            (
                "sha256:a9f77d9445b1a899d6f624960034d0d8bbcd92948d5b4f56c03882f7c5bfb97d",
                "sha256:d07ac7d67ace9d62d0e70b122308207df324a3bfb86cbbe3a2cd594a1226aeb0",
                "sha256:2eabad047ed5de2811a68858df703b432899ded13beeebc55f141528ba9967b4",
                "sha256:c669d8c3d2d00bbe50d365505bdf73c43157aacfaa74c19b6cc7884b90154ad5",
            ),
        )

    def test_catalog_lists_package_digests_with_source_provenance(self) -> None:
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward])
        package = catalog.packages()[0]

        self.assertEqual(catalog.package_count(), 1)
        self.assertEqual(catalog.reference_count(), 0)
        self.assertEqual(catalog.diagnostic_count(), 0)
        self.assertTrue(catalog.structurally_valid())
        self.assertTrue(catalog.all_references_resolved())
        self.assertEqual(package.source_root, "/plugins")
        self.assertEqual(
            package.manifest_path,
            "/plugins/ai.branespace.fixture.contracts/plugin.json",
        )
        self.assertEqual(
            package.declared_steward_plugin_id,
            "ai.branespace.fixture.contracts",
        )
        self.assertRegex(package.semantic_profile_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(package.request_schema_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(package.response_schema_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(package.contract_digest, r"^sha256:[0-9a-f]{64}$")
        with self.assertRaises(TypeError):
            package.request_schema["type"] = "array"

    def test_catalog_resolves_provided_and_required_references(self) -> None:
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
        )
        package = steward.manifest.capabilities.contracts[0]
        digest = capability_contract_digest(
            steward_plugin_id=steward.manifest.id,
            package=package,
        )
        reference = valid_reference()
        reference["contract_digest"] = digest
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [reference],
                }
            ],
        )
        consumer = source_record(
            "ai.branespace.fixture.consumer",
            requires=["fixture.run"],
            contract_requirements=[{"name": "fixture.run", "accepts": [reference]}],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records(
            [provider, steward, consumer]
        )

        self.assertEqual(catalog.reference_count(), 2)
        self.assertTrue(catalog.all_references_resolved())
        self.assertEqual(
            [reference.direction for reference in catalog.references()],
            [
                CapabilityContractReferenceDirection.REQUIRES,
                CapabilityContractReferenceDirection.PROVIDES,
            ],
        )
        for resolved in catalog.references():
            self.assertTrue(resolved.reference_resolved)
            self.assertEqual(resolved.failure_codes, ())
            self.assertEqual(resolved.available_contract_digest, digest)

    def test_catalog_reports_missing_reference_without_structural_failure(self) -> None:
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [valid_reference()],
                }
            ],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([provider])
        reference = catalog.references()[0]

        self.assertTrue(catalog.structurally_valid())
        self.assertFalse(catalog.all_references_resolved())
        self.assertFalse(reference.reference_resolved)
        self.assertEqual(reference.failure_codes, (MISSING_CONTRACT,))
        self.assertIsNone(reference.available_contract_digest)

    def test_catalog_reports_all_applicable_reference_failures(self) -> None:
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
        )
        wrong_reference = valid_reference()
        wrong_reference["contract_digest"] = "sha256:" + "b" * 64
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.other",
                    "risk_class": "high",
                    "contract_references": [wrong_reference],
                }
            ],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])
        reference = catalog.references()[0]

        self.assertEqual(
            reference.failure_codes,
            (CONTRACT_DIGEST_MISMATCH, CAPABILITY_MISMATCH),
        )
        self.assertIsNotNone(reference.available_contract_digest)

    def test_catalog_orders_every_simultaneous_component_and_reference_failure(self) -> None:
        first = valid_package_value()
        second = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {"changed": {"type": "boolean"}},
                "required": ["changed"],
                "additionalProperties": False,
            }
        )
        second["contract_id"] = "fixture.run.variant.v1"
        second["semantic_profile"]["document"] = "Changed semantics."
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[first, second],
        )
        wrong_reference = valid_reference()
        wrong_reference["contract_digest"] = "sha256:" + "b" * 64
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.other",
                    "risk_class": "high",
                    "contract_references": [wrong_reference],
                }
            ],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])

        self.assertEqual(
            catalog.references()[0].failure_codes,
            (
                SEMANTIC_PROFILE_IDENTITY_CONFLICT,
                SCHEMA_IDENTITY_CONFLICT,
                CONTRACT_DIGEST_MISMATCH,
                CAPABILITY_MISMATCH,
            ),
        )

    def test_schema_identity_conflict_is_visible_and_blocks_affected_reference(self) -> None:
        first = valid_package_value()
        second = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {"changed": {"type": "boolean"}},
                "required": ["changed"],
                "additionalProperties": False,
            }
        )
        second["contract_id"] = "fixture.run.variant.v1"
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[first, second],
        )
        first_package = steward.manifest.capabilities.contracts[0]
        reference = valid_reference()
        reference["contract_digest"] = capability_contract_digest(
            steward_plugin_id=steward.manifest.id,
            package=first_package,
        )
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [reference],
                }
            ],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])

        self.assertFalse(catalog.structurally_valid())
        self.assertFalse(catalog.all_references_resolved())
        self.assertEqual(catalog.diagnostic_count(), 1)
        diagnostic = catalog.diagnostics()[0]
        self.assertEqual(diagnostic.code, CAPABILITY_SCHEMA_IDENTITY_CONFLICT)
        self.assertEqual(diagnostic.component_role, "request_schema")
        self.assertEqual(diagnostic.component_id, "fixture.run.request.v1")
        self.assertEqual(
            diagnostic.affected_contract_ids,
            ("fixture.run.v1", "fixture.run.variant.v1"),
        )
        self.assertEqual(catalog.references()[0].failure_codes, (SCHEMA_IDENTITY_CONFLICT,))

    def test_semantic_profile_identity_conflict_is_visible_and_blocks_affected_reference(
        self,
    ) -> None:
        first = valid_package_value()
        second = valid_package_value()
        second["contract_id"] = "fixture.run.variant.v1"
        second["semantic_profile"]["document"] = "Contradictory semantics."
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[first, second],
        )
        first_package = steward.manifest.capabilities.contracts[0]
        reference = valid_reference()
        reference["contract_digest"] = capability_contract_digest(
            steward_plugin_id=steward.manifest.id,
            package=first_package,
        )
        provider = source_record(
            "ai.branespace.fixture.provider",
            provides=[
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [reference],
                }
            ],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])

        self.assertFalse(catalog.structurally_valid())
        self.assertFalse(catalog.all_references_resolved())
        self.assertEqual(catalog.diagnostic_count(), 1)
        diagnostic = catalog.diagnostics()[0]
        self.assertEqual(diagnostic.code, CAPABILITY_SEMANTIC_PROFILE_IDENTITY_CONFLICT)
        self.assertEqual(diagnostic.component_role, "semantic_profile")
        self.assertEqual(diagnostic.component_id, "fixture.run.semantics.v1")
        self.assertEqual(
            diagnostic.affected_contract_ids,
            ("fixture.run.v1", "fixture.run.variant.v1"),
        )
        self.assertEqual(
            catalog.references()[0].failure_codes,
            (SEMANTIC_PROFILE_IDENTITY_CONFLICT,),
        )

    def test_same_contract_id_under_different_stewards_remains_distinct(self) -> None:
        first = source_record(
            "ai.branespace.fixture.first",
            contracts=[valid_package_value()],
        )
        second = source_record(
            "ai.branespace.fixture.second",
            contracts=[valid_package_value()],
        )

        catalog = DeclaredCapabilityContractCatalog.from_source_records([second, first])

        self.assertEqual(catalog.package_count(), 2)
        self.assertEqual(
            [package.declared_steward_plugin_id for package in catalog.packages()],
            ["ai.branespace.fixture.first", "ai.branespace.fixture.second"],
        )
        self.assertNotEqual(
            catalog.packages()[0].contract_digest,
            catalog.packages()[1].contract_digest,
        )

    def test_package_digest_excludes_release_provenance_and_provider_risk(self) -> None:
        first = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
            version="0.1.0",
            source_root="/plugins/first",
            provides=[{"name": "fixture.other", "risk_class": "low"}],
        )
        second = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
            version="9.9.9",
            source_root="/plugins/second",
            provides=[{"name": "fixture.other", "risk_class": "critical"}],
        )

        first_package = DeclaredCapabilityContractCatalog.from_source_records([first]).packages()[0]
        second_package = DeclaredCapabilityContractCatalog.from_source_records([second]).packages()[
            0
        ]

        self.assertNotEqual(first_package.source_root, second_package.source_root)
        self.assertNotEqual(first.manifest.version, second.manifest.version)
        self.assertNotEqual(
            first.manifest.capabilities.provides[0].risk_class,
            second.manifest.capabilities.provides[0].risk_class,
        )
        self.assertEqual(first_package.contract_digest, second_package.contract_digest)

    def test_duplicate_steward_source_records_are_not_collapsed(self) -> None:
        record = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[valid_package_value()],
        )

        with self.assertRaisesRegex(CapabilityContractCatalogError, "conflict-free"):
            DeclaredCapabilityContractCatalog.from_source_records([record, record])

    def test_catalog_rejects_record_budget_before_resolution_or_sorting(self) -> None:
        records = [large_reference_record(index) for index in range(17)]

        with self.assertRaises(CapabilityContractCatalogLimitError):
            DeclaredCapabilityContractCatalog.from_source_records(records)

    def test_catalog_applies_caller_remaining_budget_before_final_sort(self) -> None:
        first = valid_package_value()
        second = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {"changed": {"type": "boolean"}},
                "required": ["changed"],
                "additionalProperties": False,
            }
        )
        second["contract_id"] = "fixture.run.variant.v1"
        steward = source_record(
            "ai.branespace.fixture.contracts",
            contracts=[first, second],
        )

        with self.assertRaises(CapabilityContractCatalogLimitError):
            DeclaredCapabilityContractCatalog.from_source_records(
                [steward],
                maximum_records=2,
            )


def source_record(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    source_root: str = "/plugins",
    contracts: list[dict[str, object]] | None = None,
    provides: list[dict[str, object]] | None = None,
    requires: list[str] | None = None,
    contract_requirements: list[dict[str, object]] | None = None,
) -> SourcePluginRecord:
    manifest = PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "contracts": contracts or [],
                "provides": provides or [],
                "requires": requires or [],
                "contract_requirements": contract_requirements or [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )
    return SourcePluginRecord(
        source_root=source_root,
        manifest_path=f"{source_root}/{plugin_id}/plugin.json",
        manifest=manifest,
    )


def large_reference_record(index: int) -> SourcePluginRecord:
    provides = []
    for provided_index in range(8):
        references = []
        for reference_index in range(32):
            references.append(
                {
                    "steward_plugin_id": "ai.branespace.fixture.contracts",
                    "contract_id": (
                        f"fixture.contract_{index}_{provided_index}_{reference_index}.v1"
                    ),
                    "contract_digest": "sha256:" + "a" * 64,
                }
            )
        provides.append(
            {
                "name": f"fixture.run_{provided_index}",
                "risk_class": "high",
                "contract_references": references,
            }
        )
    return source_record(f"ai.branespace.fixture.provider_{index}", provides=provides)


if __name__ == "__main__":
    unittest.main()
