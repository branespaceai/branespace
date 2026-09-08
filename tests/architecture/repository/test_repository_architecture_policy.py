from __future__ import annotations

import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.architecture_guard import (
    check_repository,
    format_findings,
    inspect_plugin_runtime_import_boundaries,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT
from tools.repository_paths import find_repository_root
from tools.test_tiers import (
    LANES,
    LaneExpectation,
    TestTierManifest,
    TestTierManifestError,
    TestTierStructure,
    load_test_tier_manifest,
    module_map_digest,
    test_id_digest,
    validate_manifest_structure,
    validate_test_id_inventory,
)


class RepositoryArchitecturePolicyTests(unittest.TestCase):
    def test_repository_satisfies_architecture_policy(self) -> None:
        future_nested_test = (
            PROJECT_ROOT / "tests" / "future" / "nested" / "test_repository_paths.py"
        )
        self.assertEqual(find_repository_root(future_nested_test), PROJECT_ROOT)

        report = check_repository(PROJECT_ROOT)

        self.assertFalse(
            report.errors,
            "Repository architecture policy failures:\n" + format_findings(report.errors),
        )

        manifest = load_test_tier_manifest()
        structure = validate_manifest_structure(PROJECT_ROOT, manifest)
        self.assertEqual(len(structure.assignments), 941)
        self.assertEqual(
            Counter(structure.assignments.values()),
            {"architecture": 52, "contract": 81, "integration": 509, "system": 86, "unit": 213},
        )
        self.assertEqual(
            module_map_digest(structure.assignments),
            "7348172be972eb4a1e7a6f751a78fa2cda65e90659ca50a7ce1d468c76cb198d",
        )
        self.assertEqual(
            structure.fast_support,
            {
                "tests.support.capabilities.capability_contract_fixture": "contract",
                "tests.support.models.inference_contract_vectors": "contract",
            },
        )
        self.assertEqual(manifest.test_count, 8853)
        self.assertEqual(
            manifest.test_id_sha256,
            "69ffcd364d4e7c5cbf7b6dac9ec6e8eafb18a5966c52ad5b4bead51a30068d5c",
        )
        self.assertEqual(
            manifest.live_test_id,
            "tests.integration.models.providers.test_ollama_embedding_provider_runtime."
            "OllamaEmbeddingLiveSmokeTests.test_qwen3_embedding_0_6b",
        )
        self.assertEqual(
            {
                lane: (expectation.test_count, expectation.test_id_sha256)
                for lane, expectation in manifest.lanes
            },
            {
                "unit": (2053, "28b2d3c5d3950e7c7568a4762bf47d6e535665f94e6eb65ab5ea56e10b80369c"),
                "contract": (
                    796,
                    "d833cb2f005a3b7542cfda60e319b2bf8e6ce08a01b3884f8262eb56609dbbeb",
                ),
                "architecture": (
                    442,
                    "4f70a9ada1678594cbe00dcd621bdd23e17e6417eef59290327914429010aac9",
                ),
                "fast": (3291, "8777a04bc0dcd081d172f2ac05813ab734ab42796370a9024025d750ece7202e"),
                "integration": (
                    4807,
                    "d3eb004327b86805edb5be4e719790212b8cd9579988c60854f1f9d321fec6f7",
                ),
                "system": (754, "64ecf6bab513401ce696a892e4738f76ce2b6e222dec8890cd08883b87e6f0ca"),
                "extended": (
                    5561,
                    "6ca47b7b5c8c2cdb7e36a05b5581b2087b6ef4b3bd8dd504a707e2fa3da22110",
                ),
                "live": (1, "d0468b1101958087ae2f22cd50f6961c29ac6e386996b7f41e136daad8c24aef"),
            },
        )

        first_assignment = manifest.modules[0]
        without_first = replace(manifest, modules=manifest.modules[1:])
        with_stale = replace(
            manifest,
            modules=manifest.modules
            + (("tests.unit.synthetic.test_stale_manifest_entry", "unit"),),
        )
        with_duplicate = replace(
            manifest,
            modules=(
                manifest.modules[0],
                manifest.modules[0],
                *manifest.modules[1:],
            ),
        )
        with_unknown_category = replace(
            manifest,
            modules=((first_assignment[0], "unknown"), *manifest.modules[1:]),
        )
        with_unsorted_assignments = replace(
            manifest,
            modules=(manifest.modules[1], manifest.modules[0], *manifest.modules[2:]),
        )
        live_module = next(
            module_name
            for module_name, _category in manifest.modules
            if manifest.live_test_id.startswith(f"{module_name}.")
        )
        with_nonintegration_live_base = replace(
            manifest,
            modules=tuple(
                (module_name, "unit" if module_name == live_module else category)
                for module_name, category in manifest.modules
            ),
        )
        with_missing_support = replace(
            manifest,
            fast_support=(("tests.support.missing_test_tier_support", "contract"),),
        )
        with_reordered_lanes = replace(manifest, lanes=tuple(reversed(manifest.lanes)))
        for invalid_manifest in (
            without_first,
            with_stale,
            with_duplicate,
            with_unknown_category,
            with_unsorted_assignments,
            with_nonintegration_live_base,
            with_missing_support,
            with_reordered_lanes,
        ):
            with self.assertRaises(TestTierManifestError):
                validate_manifest_structure(PROJECT_ROOT, invalid_manifest)

        synthetic_ids = (
            "tests.architecture.synthetic.test_architecture.Case.test_architecture",
            "tests.contract.synthetic.test_contract.Case.test_contract",
            "tests.integration.synthetic.test_integration.Case.test_integration",
            "tests.integration.synthetic.test_live.Case.test_live",
            "tests.system.synthetic.test_system.Case.test_system",
            "tests.unit.synthetic.test_unit.Case.test_unit",
        )
        synthetic_assignments = {
            "tests.architecture.synthetic.test_architecture": "architecture",
            "tests.contract.synthetic.test_contract": "contract",
            "tests.integration.synthetic.test_integration": "integration",
            "tests.integration.synthetic.test_live": "integration",
            "tests.system.synthetic.test_system": "system",
            "tests.unit.synthetic.test_unit": "unit",
        }

        def expectation(*test_ids: str) -> LaneExpectation:
            return LaneExpectation(
                test_count=len(test_ids),
                test_id_sha256=test_id_digest(test_ids),
            )

        synthetic_manifest = TestTierManifest(
            schema_version=2,
            test_count=len(synthetic_ids),
            test_id_sha256=test_id_digest(synthetic_ids),
            live_test_id="tests.integration.synthetic.test_live.Case.test_live",
            lanes=(
                ("unit", expectation("tests.unit.synthetic.test_unit.Case.test_unit")),
                (
                    "contract",
                    expectation("tests.contract.synthetic.test_contract.Case.test_contract"),
                ),
                (
                    "architecture",
                    expectation(
                        "tests.architecture.synthetic.test_architecture.Case.test_architecture"
                    ),
                ),
                (
                    "fast",
                    expectation(
                        "tests.architecture.synthetic.test_architecture.Case.test_architecture",
                        "tests.contract.synthetic.test_contract.Case.test_contract",
                        "tests.unit.synthetic.test_unit.Case.test_unit",
                    ),
                ),
                (
                    "integration",
                    expectation(
                        "tests.integration.synthetic.test_integration.Case.test_integration"
                    ),
                ),
                ("system", expectation("tests.system.synthetic.test_system.Case.test_system")),
                (
                    "extended",
                    expectation(
                        "tests.integration.synthetic.test_integration.Case.test_integration",
                        "tests.system.synthetic.test_system.Case.test_system",
                    ),
                ),
                ("live", expectation("tests.integration.synthetic.test_live.Case.test_live")),
            ),
            fast_support=(),
            modules=tuple(sorted(synthetic_assignments.items())),
        )
        synthetic_structure = TestTierStructure(
            assignments=synthetic_assignments,
            module_paths={},
            fast_support={},
        )
        synthetic_lanes = validate_test_id_inventory(
            synthetic_manifest,
            synthetic_structure,
            synthetic_ids,
        )
        operational_lane_sets = [
            set(synthetic_lanes[lane]) for lane in ("fast", "extended", "live")
        ]
        self.assertFalse(operational_lane_sets[0] & operational_lane_sets[1])
        self.assertFalse(operational_lane_sets[0] & operational_lane_sets[2])
        self.assertFalse(operational_lane_sets[1] & operational_lane_sets[2])
        self.assertEqual(set().union(*operational_lane_sets), set(synthetic_ids))

        with self.assertRaises(TestTierManifestError):
            validate_test_id_inventory(
                replace(synthetic_manifest, test_count=7),
                synthetic_structure,
                synthetic_ids,
            )
        with self.assertRaises(TestTierManifestError):
            validate_test_id_inventory(
                replace(synthetic_manifest, test_id_sha256="0" * 64),
                synthetic_structure,
                synthetic_ids,
            )
        with self.assertRaises(TestTierManifestError):
            validate_test_id_inventory(
                replace(
                    synthetic_manifest,
                    live_test_id="test_live.Case.test_stale",
                ),
                synthetic_structure,
                synthetic_ids,
            )
        unit_lane_index = LANES.index("unit")
        stale_lane_declarations = list(synthetic_manifest.lanes)
        stale_lane_declarations[unit_lane_index] = (
            "unit",
            LaneExpectation(
                test_count=2,
                test_id_sha256=synthetic_manifest.lanes[unit_lane_index][1].test_id_sha256,
            ),
        )
        with self.assertRaises(TestTierManifestError):
            validate_test_id_inventory(
                replace(
                    synthetic_manifest,
                    lanes=tuple(stale_lane_declarations),
                ),
                synthetic_structure,
                synthetic_ids,
            )

        with TemporaryDirectory() as directory:
            synthetic_root = Path(directory)
            plugin_root = synthetic_root / "plugin"
            plugin_root.mkdir()
            (plugin_root / "plugin.json").write_text(
                '{"runtime_artifacts":["runtime.py"]}',
                encoding="utf-8",
            )
            (plugin_root / "runtime.py").write_text(
                "\n".join(
                    (
                        "from branespace.kernel.domain import model_inference",
                        "from branespace.plugin_api import contracts",
                        "from branespace.app import runtime",
                        "from branespace.plugin_api.contracts.models.infer_v1 "
                        "import ModelInferenceRequest",
                        "from branespace.plugin_api.contracts.models.embed_v1 "
                        "import ModelEmbeddingRequest",
                        "from branespace.plugin_api.contracts.models.embed_multimodal_v1 "
                        "import ModelMultimodalEmbeddingRequest",
                        "from branespace.plugin_api.contracts.models.infer_contextual_v1 "
                        "import ContextualModelInferenceRequest",
                        "from branespace.plugin_api.contracts.computer.trusted_host_v1 "
                        "import ComputerExecutionRequest",
                        "from branespace.plugin_api.runtime.computer.execution_v1 "
                        "import ComputerExecutionProviderContext",
                        "from branespace.plugin_api.runtime.provider_failure_v1 "
                        "import CapabilityProviderFailure",
                        "from branespace.plugin_api.contracts.tools.image_generate_v1 "
                        "import ImageGenerationRequest",
                        "from branespace.plugin_api.contracts.tools.image_generate_v2 "
                        "import ImageGenerationResponse",
                        "from branespace.plugin_api.contracts.tools.web_search_v1 "
                        "import WebSearchRequest",
                        "from branespace.plugin_api.contracts.domain_records."
                        "external_authority_v1 import DomainRecordExternalAuthorityRequest",
                        "from branespace.plugin_api.runtime.domain_records."
                        "external_authority_v1 import "
                        "DomainRecordExternalAuthorityProviderContext",
                        "from branespace.plugin_api.contracts.spatial."
                        "semantic_neighborhood_rank_v2 import "
                        "SpatialSemanticNeighborhoodRankV2Request",
                        "from branespace.plugin_api.contracts.spatial."
                        "semantic_record_neighborhood_rank_v2 import "
                        "SpatialSemanticRecordNeighborhoodRankV2Request",
                        "from branespace.plugin_api.contracts.relevance.query_v1 "
                        "import RelevanceQueryRequest",
                    )
                ),
                encoding="utf-8",
            )
            (plugin_root / "undeclared.py").write_text(
                "from branespace.kernel.domain import model_embedding\n",
                encoding="utf-8",
            )
            import_findings = inspect_plugin_runtime_import_boundaries(
                synthetic_root,
                (
                    "plugin/plugin.json",
                    "plugin/runtime.py",
                    "plugin/undeclared.py",
                ),
            )

        self.assertEqual(
            tuple((finding.path, finding.message) for finding in import_findings),
            (
                (
                    "plugin/runtime.py",
                    "imports an unapproved Core module branespace.app on line 3; "
                    "production plugins may import only the sixteen exact versioned "
                    "plugin_api leaves",
                ),
                (
                    "plugin/runtime.py",
                    "imports non-leaf plugin-author API module "
                    "branespace.plugin_api on line 2; production plugins may import "
                    "only the sixteen exact versioned plugin_api leaves",
                ),
                (
                    "plugin/runtime.py",
                    "imports private Core module branespace.kernel.domain on line 1; "
                    "production plugins may import only the sixteen exact versioned "
                    "plugin_api leaves",
                ),
            ),
        )
        stale_lane_declarations[unit_lane_index] = (
            "unit",
            LaneExpectation(test_count=1, test_id_sha256="0" * 64),
        )
        with self.assertRaises(TestTierManifestError):
            validate_test_id_inventory(
                replace(
                    synthetic_manifest,
                    lanes=tuple(stale_lane_declarations),
                ),
                synthetic_structure,
                synthetic_ids,
            )


if __name__ == "__main__":
    unittest.main()
