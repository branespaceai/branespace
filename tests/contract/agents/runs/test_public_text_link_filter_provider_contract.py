from __future__ import annotations

import ast
import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.plugins.catalog import (
    CONFORMANCE_PLUGIN_SOURCE_ROOT,
    PLUGIN_SOURCE_ROOTS,
)

PLUGIN_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
PLUGIN_DIRECTORY = PLUGIN_ROOT / "provider.public_text_link_filter"
RUNTIME_PATH = PLUGIN_DIRECTORY / "public_text_link_filter_provider.py"
PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"


class PublicTextLinkFilterProviderContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        cls.record = next(
            record for record in cls.discovery.records if record.manifest.id == PLUGIN_ID
        )
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.reference = next(
            reference
            for reference in cls.catalog.references()
            if reference.declaring_plugin_id == PLUGIN_ID
        )
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id
            == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
            and package.contract_id == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
        )

    def test_manifest_declares_one_exact_high_risk_contextless_provider_package(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())

        manifest = self.record.manifest
        self.assertEqual(manifest.id, PLUGIN_ID)
        self.assertEqual(manifest.name, "Public Text Link Filter Provider")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "provider")
        self.assertEqual(
            dict(manifest.entrypoints),
            {"python": "public_text_link_filter_provider:register"},
        )
        self.assertEqual(
            manifest.runtime_artifacts,
            ("public_text_link_filter_provider.py",),
        )
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(
            provided.name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertEqual(len(provided.contract_references), 1)
        declared_reference = provided.contract_references[0]
        self.assertEqual(
            (
                declared_reference.steward_plugin_id,
                declared_reference.contract_id,
                declared_reference.contract_digest,
            ),
            (
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
                AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
            ),
        )

        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.capabilities.contracts, ())
        self.assertEqual(manifest.capabilities.contract_requirements, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(dict(manifest.settings_schema), {})
        self.assertEqual(manifest.settings_actions, ())
        self.assertEqual(manifest.connection_types, ())

    def test_declared_reference_resolves_to_the_exact_core_package(self) -> None:
        reference = self.reference
        self.assertIs(
            reference.direction,
            CapabilityContractReferenceDirection.PROVIDES,
        )
        self.assertEqual(
            reference.capability_name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertEqual(
            reference.declared_steward_plugin_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
        )
        self.assertEqual(
            reference.contract_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        )
        self.assertEqual(
            reference.declared_contract_digest,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )
        self.assertEqual(
            reference.available_contract_digest,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )
        self.assertTrue(reference.reference_resolved)
        self.assertEqual(reference.failure_codes, ())
        self.assertEqual(
            self.package.contract_digest,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )
        self.assertEqual(
            self.package.capability_name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )

    def test_runtime_artifact_is_closed_local_code_with_no_core_or_effect_imports(self) -> None:
        source = RUNTIME_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports: list[tuple[str, tuple[str, ...]]] = []
        direct_calls: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend((alias.name, ()) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(
                    (
                        node.module or "",
                        tuple(alias.name for alias in node.names),
                    )
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                direct_calls.add(node.func.id)

        self.assertEqual(
            tuple(imports),
            (
                ("__future__", ("annotations",)),
                ("json", ()),
                ("re", ()),
                ("collections.abc", ("Mapping", "Sequence")),
            ),
        )
        self.assertTrue(all(not module.startswith("branespace") for module, _ in imports))
        self.assertTrue(
            direct_calls.isdisjoint(
                {
                    "breakpoint",
                    "compile",
                    "eval",
                    "exec",
                    "input",
                    "open",
                    "print",
                    "__import__",
                }
            )
        )
        self.assertNotIn("logging", source)
        self.assertNotIn("secret", source.lower())
        self.assertNotIn("settings", source.lower())
        self.assertNotIn("egress", source.lower())

    def test_artifact_explicitly_disclaims_semantic_safety(self) -> None:
        source = RUNTIME_PATH.read_text(encoding="utf-8")

        self.assertIn("not a sanitizer", source)
        self.assertIn("no semantic safety", source)
        self.assertIn(
            "PUBLIC_TEXT_LINK_FILTER_PROVIDES_SEMANTIC_SAFETY_GUARANTEE = False",
            source,
        )


if __name__ == "__main__":
    unittest.main()
