from __future__ import annotations

import ast
import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

FIXTURE_ROOT = REPOSITORY_ROOT / "tests" / "fixtures" / "construction_operator_catalog"
CONSTRUCTION_TRANSFORM = "construction.transform"

METADATA_PLUGIN_ID = "com.example.metadata"
METADATA_PROVIDER_ID = "com.example.metadata.shared_projection"
METADATA_CONTRACT_ID = "construction.transform.asset_metadata.v1"
METADATA_RUNTIME = (
    FIXTURE_ROOT / "app.structured_publication" / "structured_publication_operator.py"
)

EXTERNAL_METADATA_PLUGIN_ID = "org.example.metadata_stamp"
EXTERNAL_METADATA_PROVIDER_ID = "org.example.metadata_stamp.classification_prefix"
EXTERNAL_METADATA_RUNTIME = (
    FIXTURE_ROOT / "provider.external_metadata_stamp" / "external_metadata_stamp_operator.py"
)

GEOMETRY_PLUGIN_ID = "org.example.geometry"
GEOMETRY_PROVIDER_ID = "org.example.geometry.micrometer_normalizer"
GEOMETRY_CONTRACT_ID = "construction.transform.mesh_vertices.v1"
GEOMETRY_RUNTIME = FIXTURE_ROOT / "provider.integer_geometry" / "integer_geometry_operator.py"

FRONTEND_PLUGIN_ID = "com.example.frontend_only"

# Filled from the exact normalized ADR-117 packages. Contract reference and
# runtime-sidecar values must change whenever either package changes.
EXPECTED_DIGESTS = {
    METADATA_PLUGIN_ID: "sha256:3da6210604d28750e4cf2445412c21ffe6d136853ed5e3c135a27edb1972edec",
    GEOMETRY_PLUGIN_ID: "sha256:efbfed2052bae400805a27693b97ed2ab9ace2e8ef499c9cdb7d04caa72038e3",
}


class PluginAuthoredConstructionContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins((FIXTURE_ROOT,))
        cls.records = {record.manifest.id: record for record in cls.discovery.records}
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.packages = {
            (package.declared_steward_plugin_id, package.contract_id): package
            for package in cls.catalog.packages()
        }
        cls.references = {
            reference.declaring_plugin_id: reference for reference in cls.catalog.references()
        }

    def test_isolated_catalog_contains_two_subjects_external_joiner_and_plain_app(
        self,
    ) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(
            set(self.records),
            {
                METADATA_PLUGIN_ID,
                EXTERNAL_METADATA_PLUGIN_ID,
                GEOMETRY_PLUGIN_ID,
                FRONTEND_PLUGIN_ID,
            },
        )
        self.assertEqual(self.catalog.package_count(), 2)
        self.assertEqual(self.catalog.reference_count(), 3)
        self.assertEqual(self.catalog.diagnostic_count(), 0)
        self.assertTrue(self.catalog.structurally_valid())
        self.assertTrue(self.catalog.all_references_resolved())

    def test_each_operator_provides_one_exact_high_risk_contribution_for_its_steward(self) -> None:
        cases = (
            (
                METADATA_PLUGIN_ID,
                METADATA_PROVIDER_ID,
                METADATA_RUNTIME,
                METADATA_PLUGIN_ID,
                METADATA_CONTRACT_ID,
            ),
            (
                GEOMETRY_PLUGIN_ID,
                GEOMETRY_PROVIDER_ID,
                GEOMETRY_RUNTIME,
                GEOMETRY_PLUGIN_ID,
                GEOMETRY_CONTRACT_ID,
            ),
            (
                EXTERNAL_METADATA_PLUGIN_ID,
                EXTERNAL_METADATA_PROVIDER_ID,
                EXTERNAL_METADATA_RUNTIME,
                METADATA_PLUGIN_ID,
                METADATA_CONTRACT_ID,
            ),
        )
        for plugin_id, provider_id, runtime, steward, contract_id in cases:
            with self.subTest(plugin_id=plugin_id):
                capabilities = self.records[plugin_id].manifest.capabilities
                digest = EXPECTED_DIGESTS[steward]
                if plugin_id == steward:
                    self.assertEqual(len(capabilities.contracts), 1)
                    package = self.packages[(steward, contract_id)]
                    self.assertEqual(package.capability_name, CONSTRUCTION_TRANSFORM)
                    self.assertEqual(package.contract_digest, digest)
                    self.assertNotEqual(package.request_schema_id, package.response_schema_id)
                    self.assertEqual(
                        package.request_schema_language, "branespace.closed_json_schema.v1"
                    )
                    self.assertEqual(
                        package.response_schema_language, "branespace.closed_json_schema.v1"
                    )
                    self.assertEqual(package.request_schema, package.response_schema)
                    self.assertEqual(package.request_schema["type"], "object")
                    self.assertIs(package.request_schema["additionalProperties"], False)
                else:
                    self.assertEqual(capabilities.contracts, ())

                self.assertEqual(len(capabilities.provides), 1)
                provided = capabilities.provides[0]
                self.assertEqual(provided.name, CONSTRUCTION_TRANSFORM)
                self.assertIs(provided.risk_class, RiskClass.HIGH)
                self.assertEqual(len(provided.contract_references), 1)
                declared = provided.contract_references[0]
                self.assertEqual(declared.steward_plugin_id, steward)
                self.assertEqual(declared.contract_id, contract_id)
                self.assertEqual(declared.contract_digest, digest)

                reference = self.references[plugin_id]
                self.assertIs(reference.direction, CapabilityContractReferenceDirection.PROVIDES)
                self.assertEqual(reference.capability_name, CONSTRUCTION_TRANSFORM)
                self.assertEqual(reference.declared_steward_plugin_id, steward)
                self.assertEqual(reference.contract_id, contract_id)
                self.assertEqual(reference.declared_contract_digest, digest)
                self.assertEqual(reference.available_contract_digest, digest)
                self.assertTrue(reference.reference_resolved)
                self.assertEqual(reference.failure_codes, ())

                source = runtime.read_text(encoding="utf-8")
                self.assertIn(provider_id, source)
                self.assertIn(steward, source)
                self.assertIn(digest, source)
                registrations = []
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                        self.assertNotIn(
                            node.func.attr, ("declare_provider_contract", "provide_capability")
                        )
                        if node.func.attr == "provide_construction_operator":
                            registrations.append(node)
                self.assertEqual(len(registrations), 1)
                call = registrations[0]
                self.assertEqual(call.args, [])
                self.assertEqual(
                    {keyword.arg for keyword in call.keywords},
                    {
                        "contract_digest",
                        "contract_id",
                        "handler",
                        "provider_id",
                        "steward_plugin_id",
                    },
                )

    def test_metadata_and_geometry_are_materially_different_subject_families(self) -> None:
        metadata = self.packages[(METADATA_PLUGIN_ID, METADATA_CONTRACT_ID)]
        geometry = self.packages[(GEOMETRY_PLUGIN_ID, GEOMETRY_CONTRACT_ID)]

        self.assertNotEqual(metadata.request_schema, geometry.request_schema)
        self.assertEqual(
            set(metadata.request_schema["properties"]),
            {"record", "schema_version"},
        )
        self.assertEqual(
            set(geometry.request_schema["properties"]),
            {"schema_version", "unit", "vertices"},
        )
        self.assertNotEqual(metadata.semantic_profile_document, geometry.semantic_profile_document)

    def test_mixed_app_is_explicit_per_operator_while_frontend_only_app_is_not(self) -> None:
        mixed = self.records[METADATA_PLUGIN_ID].manifest
        frontend = self.records[FRONTEND_PLUGIN_ID].manifest

        self.assertEqual(set(mixed.entrypoints), {"python", "web"})
        self.assertEqual(
            tuple(item.name for item in mixed.capabilities.provides),
            (CONSTRUCTION_TRANSFORM,),
        )
        self.assertEqual(dict(frontend.entrypoints), {"web": "frontend_only.app:mount"})
        self.assertEqual(frontend.capabilities.contracts, ())
        self.assertEqual(frontend.capabilities.provides, ())
        self.assertNotIn(FRONTEND_PLUGIN_ID, self.references)


if __name__ == "__main__":
    unittest.main()
