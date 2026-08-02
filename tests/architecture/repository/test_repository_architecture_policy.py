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
        self.assertEqual(len(structure.assignments), 482)
        self.assertEqual(
            Counter(structure.assignments.values()),
            {
                "unit": 47,
                "contract": 36,
                "architecture": 37,
                "integration": 307,
                "system": 55,
            },
        )
        self.assertEqual(
            module_map_digest(structure.assignments),
            "0e77ea81520f9cfa594b86d2a3789b5dd52154c254027c98b7ff1ff6b94e14fb",
        )
        self.assertEqual(
            structure.fast_support,
            {
                "tests.support.capabilities.capability_contract_fixture": "contract",
                "tests.support.models.inference_contract_vectors": "contract",
            },
        )
        self.assertEqual(manifest.test_count, 5012)
        self.assertEqual(
            manifest.test_id_sha256,
            "901a65855cdfd8160897007e426a85a269bf00c89f34261b5f5653a9711dbdc9",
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
                "unit": (
                    519,
                    "5032dd77fd743eeb4fb16743812c8c18bae5b6ef6f01f257df8bc1daa1df21c6",
                ),
                "contract": (
                    406,
                    "6701c4cd88ca615fd06fc558a6c8beecadb5ec24639aa9dcdec26157c6324075",
                ),
                "architecture": (
                    354,
                    "79363f57a2fa09be2218fb54e83c5911c2e608ec77a81ccffecfe47094adc385",
                ),
                "fast": (
                    1279,
                    "dae2c8c7719cfa95ef32741b3c30a311b98ea223edcad5aa3e31b584c7abde1d",
                ),
                "integration": (
                    3193,
                    "8f3fe021324d208ee234b9fbe944d95063ad2460be7a1ddeaf214f0ecda1f788",
                ),
                "system": (
                    539,
                    "3d60e1b44b7fd685a36fdb744857ca0eee39cdc6e17b2accccfd5cf8d5cb0eab",
                ),
                "extended": (
                    3732,
                    "b7a352d22441152e57ebbeb5612519d39b8d3d7b48c85e8ecf260fac3ea697ce",
                ),
                "live": (
                    1,
                    "d0468b1101958087ae2f22cd50f6961c29ac6e386996b7f41e136daad8c24aef",
                ),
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
                        "from branespace.plugin_api.contracts.computer.trusted_host_v1 "
                        "import ComputerExecutionRequest",
                        "from branespace.plugin_api.runtime.computer.execution_v1 "
                        "import ComputerExecutionProviderContext",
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
                    "production plugins may import only the four exact versioned "
                    "plugin_api leaves",
                ),
                (
                    "plugin/runtime.py",
                    "imports non-leaf plugin-author API module "
                    "branespace.plugin_api on line 2; production plugins may import "
                    "only the four exact versioned plugin_api leaves",
                ),
                (
                    "plugin/runtime.py",
                    "imports private Core module branespace.kernel.domain on line 1; "
                    "production plugins may import only the four exact versioned "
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
