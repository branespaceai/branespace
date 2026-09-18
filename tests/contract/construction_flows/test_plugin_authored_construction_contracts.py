from __future__ import annotations

import ast
import unittest
from pathlib import Path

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

    def test_each_operator_is_one_exact_high_risk_self_stewarded_contribution(
        self,
    ) -> None:
        cases = (
            (
                METADATA_PLUGIN_ID,
                METADATA_PROVIDER_ID,
                METADATA_CONTRACT_ID,
                METADATA_RUNTIME,
            ),
            (
                GEOMETRY_PLUGIN_ID,
                GEOMETRY_PROVIDER_ID,
                GEOMETRY_CONTRACT_ID,
                GEOMETRY_RUNTIME,
            ),
        )
        for plugin_id, provider_id, contract_id, runtime_path in cases:
            with self.subTest(plugin_id=plugin_id):
                record = self.records[plugin_id]
                manifest = record.manifest
                self.assertEqual(len(manifest.capabilities.contracts), 1)
                self.assertEqual(len(manifest.capabilities.provides), 1)
                provided = manifest.capabilities.provides[0]
                self.assertEqual(provided.name, CONSTRUCTION_TRANSFORM)
                self.assertIs(provided.risk_class, RiskClass.HIGH)
                self.assertEqual(len(provided.contract_references), 1)
                declared = provided.contract_references[0]
                self.assertEqual(
                    (
                        declared.steward_plugin_id,
                        declared.contract_id,
                        declared.contract_digest,
                    ),
                    (plugin_id, contract_id, EXPECTED_DIGESTS[plugin_id]),
                )

                package = self.packages[(plugin_id, contract_id)]
                self.assertEqual(package.capability_name, CONSTRUCTION_TRANSFORM)
                self.assertEqual(package.contract_digest, EXPECTED_DIGESTS[plugin_id])
                self.assertNotEqual(package.request_schema_id, package.response_schema_id)
                self.assertEqual(
                    package.request_schema_language,
                    "branespace.closed_json_schema.v1",
                )
                self.assertEqual(
                    package.response_schema_language,
                    "branespace.closed_json_schema.v1",
                )
                self.assertEqual(package.request_schema, package.response_schema)
                self.assertEqual(package.request_schema["type"], "object")
                self.assertIs(package.request_schema["additionalProperties"], False)

                reference = self.references[plugin_id]
                self.assertIs(
                    reference.direction,
                    CapabilityContractReferenceDirection.PROVIDES,
                )
                self.assertEqual(reference.capability_name, CONSTRUCTION_TRANSFORM)
                self.assertEqual(reference.declared_steward_plugin_id, plugin_id)
                self.assertEqual(reference.contract_id, contract_id)
                self.assertEqual(
                    reference.declared_contract_digest,
                    EXPECTED_DIGESTS[plugin_id],
                )
                self.assertEqual(
                    reference.available_contract_digest,
                    EXPECTED_DIGESTS[plugin_id],
                )
                self.assertTrue(reference.reference_resolved)
                self.assertEqual(reference.failure_codes, ())

                source = runtime_path.read_text(encoding="utf-8")
                calls = _runtime_registration_calls(runtime_path)
                self.assertEqual(calls.count("provide_construction_operator"), 1)
                self.assertNotIn("declare_provider_contract", calls)
                self.assertNotIn("provide_capability", calls)
                self.assertEqual(
                    _construction_registration_keywords(runtime_path),
                    {
                        "contract_digest",
                        "contract_id",
                        "handler",
                        "provider_id",
                        "steward_plugin_id",
                    },
                )
                self.assertIn(provider_id, source)
                self.assertIn(EXPECTED_DIGESTS[plugin_id], source)

    def test_external_plugin_joins_metadata_subject_without_declaring_a_package(
        self,
    ) -> None:
        manifest = self.records[EXTERNAL_METADATA_PLUGIN_ID].manifest
        self.assertEqual(manifest.capabilities.contracts, ())
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, CONSTRUCTION_TRANSFORM)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertEqual(len(provided.contract_references), 1)
        declared = provided.contract_references[0]
        self.assertEqual(
            (
                declared.steward_plugin_id,
                declared.contract_id,
                declared.contract_digest,
            ),
            (
                METADATA_PLUGIN_ID,
                METADATA_CONTRACT_ID,
                EXPECTED_DIGESTS[METADATA_PLUGIN_ID],
            ),
        )

        reference = self.references[EXTERNAL_METADATA_PLUGIN_ID]
        self.assertIs(reference.direction, CapabilityContractReferenceDirection.PROVIDES)
        self.assertEqual(reference.capability_name, CONSTRUCTION_TRANSFORM)
        self.assertEqual(reference.declared_steward_plugin_id, METADATA_PLUGIN_ID)
        self.assertEqual(reference.contract_id, METADATA_CONTRACT_ID)
        self.assertEqual(
            reference.declared_contract_digest,
            EXPECTED_DIGESTS[METADATA_PLUGIN_ID],
        )
        self.assertEqual(
            reference.available_contract_digest,
            EXPECTED_DIGESTS[METADATA_PLUGIN_ID],
        )
        self.assertTrue(reference.reference_resolved)
        self.assertEqual(reference.failure_codes, ())

        source = EXTERNAL_METADATA_RUNTIME.read_text(encoding="utf-8")
        calls = _runtime_registration_calls(EXTERNAL_METADATA_RUNTIME)
        self.assertEqual(calls.count("provide_construction_operator"), 1)
        self.assertNotIn("declare_provider_contract", calls)
        self.assertNotIn("provide_capability", calls)
        self.assertEqual(
            _construction_registration_keywords(EXTERNAL_METADATA_RUNTIME),
            {
                "contract_digest",
                "contract_id",
                "handler",
                "provider_id",
                "steward_plugin_id",
            },
        )
        self.assertIn(EXTERNAL_METADATA_PROVIDER_ID, source)
        self.assertIn(METADATA_PLUGIN_ID, source)
        self.assertIn(EXPECTED_DIGESTS[METADATA_PLUGIN_ID], source)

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


def _runtime_registration_calls(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return tuple(
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    )


def _construction_registration_keywords(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = tuple(
        node
        for node in ast.walk(tree)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "provide_construction_operator"
        )
    )
    if len(calls) != 1 or calls[0].args:
        raise AssertionError("expected one keyword-only construction registration")
    if any(keyword.arg is None for keyword in calls[0].keywords):
        raise AssertionError("construction registration must not use keyword expansion")
    return {keyword.arg for keyword in calls[0].keywords if keyword.arg is not None}


if __name__ == "__main__":
    unittest.main()
