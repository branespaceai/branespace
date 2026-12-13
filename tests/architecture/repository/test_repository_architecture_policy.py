from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.repository.architecture_guard import (
    check_repository,
    format_findings,
    inspect_plugin_runtime_import_boundaries,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT
from tools.repository.repository_paths import find_repository_root
from tools.repository.test_tiers import (
    LANES,
    LaneExpectation,
    TestTierManifest,
    TestTierManifestError,
    TestTierStructure,
    load_test_tier_manifest,
    test_id_digest,
    validate_manifest_structure,
    validate_static_test_inventory,
    validate_test_id_inventory,
)


class RepositoryArchitecturePolicyTests(unittest.TestCase):
    def test_data_layer_groups_shared_domains_beside_provider_packages(self) -> None:
        root = PROJECT_ROOT / "branespace" / "data_layer"
        packages = {entry.name for entry in root.iterdir() if (entry / "__init__.py").is_file()}
        self.assertEqual(
            packages, {"common", "mysql", "oracle", "postgresql", "sqlite", "sqlserver"}
        )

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

    def test_test_tier_manifest_covers_current_inventory(self) -> None:
        manifest = load_test_tier_manifest()
        self.assertEqual(manifest.schema_version, 5)
        structure = validate_manifest_structure(PROJECT_ROOT, manifest)
        validate_static_test_inventory(manifest, structure)
        eligible = manifest.parallel_modules
        self.assertTrue(eligible)
        self.assertLessEqual(eligible, set(structure.assignments))
        self.assertNotIn(
            "tests.architecture.repository.test_import_and_core_boundaries",
            eligible,
        )
        self.assertNotIn(
            "tests.unit.app.services.relevance.test_maintenance_worker",
            eligible,
        )
        with self.assertRaisesRegex(TestTierManifestError, "unknown module"):
            validate_manifest_structure(
                PROJECT_ROOT,
                replace(
                    manifest,
                    parallel_modules=eligible
                    | {"tests.unit.synthetic.test_unreviewed_future_module"},
                ),
            )
        focused = set(manifest.first_stable_modules)
        self.assertTrue(focused)
        self.assertTrue(
            all(structure.assignments.get(module) == "integration" for module in focused)
        )
        self.assertEqual(
            structure.fast_support,
            {
                "tests.support.capabilities.capability_contract_fixture": "contract",
                "tests.support.models.inference_contract_vectors": "contract",
            },
        )
        self.assertEqual(
            manifest.live_test_id,
            "tests.integration.models.providers.test_ollama_embedding_provider_runtime."
            "OllamaEmbeddingLiveSmokeTests.test_qwen3_embedding_0_6b",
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
        with_retired_hash_lock = replace(manifest, test_count=1)
        for invalid_manifest in (
            without_first,
            with_stale,
            with_duplicate,
            with_unknown_category,
            with_unsorted_assignments,
            with_nonintegration_live_base,
            with_missing_support,
            with_retired_hash_lock,
        ):
            with self.assertRaises(TestTierManifestError):
                validate_manifest_structure(PROJECT_ROOT, invalid_manifest)

        with self.assertRaisesRegex(TestTierManifestError, "live_test_id"):
            validate_static_test_inventory(
                replace(manifest, live_test_id=f"{live_module}.MissingClass.test_missing"),
                structure,
            )
        live_remainder = manifest.live_test_id.removeprefix(f"{live_module}.")
        with self.assertRaisesRegex(TestTierManifestError, "live_test_id"):
            validate_static_test_inventory(
                replace(manifest, live_test_id=f"{live_module}.NonexistentOuter.{live_remainder}"),
                structure,
            )
        with TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            empty_path = tmp_root / "empty_test.py"
            empty_path.write_text("from __future__ import annotations\n", encoding="utf-8")
            empty_structure = replace(
                structure,
                module_paths={**structure.module_paths, first_assignment[0]: empty_path},
            )
            with self.assertRaisesRegex(TestTierManifestError, "defines no test cases"):
                validate_static_test_inventory(manifest, empty_structure)

            spoofed_live_path = tmp_root / "spoofed_live.py"
            spoofed_live_path.write_text(
                "\n".join(
                    (
                        "import unittest",
                        "class OllamaEmbeddingLiveSmokeTests(unittest.TestCase):",
                        "    def test_qwen3_embedding_0_6b_renamed(self) -> None:",
                        "        def test_qwen3_embedding_0_6b() -> None:",
                        "            pass",
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            spoofed_structure = replace(
                structure,
                module_paths={**structure.module_paths, live_module: spoofed_live_path},
            )
            with self.assertRaisesRegex(TestTierManifestError, "live_test_id"):
                validate_static_test_inventory(manifest, spoofed_structure)

        from tests.support.architecture.http_routes import nonstandard_route_receiver_lines
        from tests.support.architecture.paths import cached_ast_walk, cached_python_ast
        from tools.repository.test_tiers import TestInventory, _selected_lane_ids

        vector = "@unknown.get(PATH)\ndef handler():\n    pass\n# eviction check\n"
        cached_ast_walk(vector)
        for index in range(40):
            cached_python_ast(f"evict_slot = {index}\n")
        self.assertIs(cached_python_ast(vector), cached_ast_walk(vector)[0])
        self.assertEqual(nonstandard_route_receiver_lines(vector), (1,))

        stale_inventory = TestInventory(
            test_ids=(f"{live_module}.OllamaEmbeddingLiveSmokeTests.test_renamed",),
            module_suites={live_module: unittest.TestSuite()},
        )
        for nonlive_lane in ("integration", "extended"):
            with self.assertRaisesRegex(TestTierManifestError, "live_test_id"):
                _selected_lane_ids(
                    lane=nonlive_lane,
                    manifest=manifest,
                    inventory=stale_inventory,
                    structure=structure,
                )

    def test_test_tier_partition_rejects_inventory_drift(self) -> None:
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

        # A class suffix can itself contain dots. A valid inventory still needs
        # exactly one module owner, including when two prefixes are registered.
        from tools.repository.test_tiers import _test_module_name

        owners = {"tests.unit.test_alpha", "tests.unit.test_alphabet"}
        self.assertEqual(
            _test_module_name("tests.unit.test_alpha.Outer.Inner.test_x", owners),
            "tests.unit.test_alpha",
        )
        with self.assertRaisesRegex(TestTierManifestError, "exactly one"):
            _test_module_name("tests.unit.test_alphanumeric.Case.test_x", owners)
        with self.assertRaisesRegex(TestTierManifestError, "exactly one"):
            _test_module_name(
                "tests.unit.test_alpha.Outer.Inner.test_x", owners | {"tests.unit.test_alpha.Outer"}
            )

        def expectation(*test_ids: str) -> LaneExpectation:
            return LaneExpectation(
                test_count=len(test_ids),
                test_id_sha256=test_id_digest(test_ids),
            )

        synthetic_manifest = TestTierManifest(
            schema_version=3,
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

        selected_module = "tests.integration.synthetic.test_integration"
        focus_id, system_id = synthetic_ids[2], synthetic_ids[4]
        split_manifest = replace(
            synthetic_manifest,
            schema_version=4,
            first_stable_modules=(selected_module,),
            lanes=synthetic_manifest.lanes
            + (
                ("first-stable-focused", expectation(focus_id)),
                ("first-stable-remaining", expectation(system_id)),
            ),
        )
        split = validate_test_id_inventory(split_manifest, synthetic_structure, synthetic_ids)
        self.assertEqual(split["first-stable-focused"], (focus_id,))
        self.assertEqual(split["first-stable-remaining"], (system_id,))
        for modules in (
            (),
            (selected_module, selected_module),
            ("tests.integration.synthetic.test_missing",),
            ("tests.unit.synthetic.test_unit",),
            ("tests.system.synthetic.test_system",),
            ("tests.integration.synthetic.test_live",),
        ):
            with self.subTest(modules=modules), self.assertRaises(TestTierManifestError):
                validate_test_id_inventory(
                    replace(split_manifest, first_stable_modules=modules),
                    synthetic_structure,
                    synthetic_ids,
                )
        for name in ("first-stable-focused", "first-stable-remaining"):
            crossed = tuple(
                (key, expectation(synthetic_ids[0]) if key == name else value)
                for key, value in split_manifest.lanes
            )
            with self.subTest(name=name), self.assertRaisesRegex(TestTierManifestError, name):
                validate_test_id_inventory(
                    replace(split_manifest, lanes=crossed), synthetic_structure, synthetic_ids
                )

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

    def test_plugin_runtime_import_boundary_rejects_private_core_imports(self) -> None:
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
                        "from branespace.plugin_api.runtime.agent_tool_contributions_v1."
                        "model_arguments import normalize_tool_arguments_json, ToolArgumentsJSONError",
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
                        "from branespace.plugin_api.contracts.models.infer_contextual_tools_v2 "
                        "import MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID",
                        "from branespace.plugin_api.contracts.models.infer_contextual_tools_v4 "
                        "import MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID",
                        "from branespace.plugin_api.contracts.models.infer_structured_v1 "
                        "import MODEL_INFER_STRUCTURED_V1_CONTRACT_ID",
                        "from branespace.plugin_api.model_context import PreparedNativeModelRequest",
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
                    "production plugins may import only the listed public plugin_api modules",
                ),
                (
                    "plugin/runtime.py",
                    "imports non-leaf plugin-author API module "
                    "branespace.plugin_api on line 2; production plugins may import "
                    "only the listed public plugin_api modules",
                ),
                (
                    "plugin/runtime.py",
                    "imports private Core module branespace.kernel.domain on line 1; "
                    "production plugins may import only the listed public plugin_api modules",
                ),
            ),
        )


class TestTierFragmentTests(unittest.TestCase):
    def fixture(self, names: tuple[str, ...] = ("test-modules-unit.toml",)) -> Path:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        path = root / "test-tiers.toml"
        path.write_text(
            'schema_version = 3\ntest_count = 1\ntest_id_sha256 = "' + "a" * 64 + '"\n'
            'live_test_id = "tests.integration.synthetic.test_live.Case.test_live"\n'
            f"module_files = {list(names)!r}\n[lanes]\n[fast_support]\n",
            encoding="utf-8",
        )
        for name in names:
            (root / name).write_text(
                '[modules]\n"tests.unit.synthetic.test_one" = "unit"\n', encoding="utf-8"
            )
        return path

    def test_explicit_fragments_combine_into_sorted_assignments(self) -> None:
        path = self.fixture(("test-modules-architecture.toml", "test-modules-unit.toml"))
        (path.parent / "test-modules-architecture.toml").write_text(
            '[modules]\n"tests.architecture.synthetic.test_one" = "architecture"\n',
            encoding="utf-8",
        )
        self.assertEqual(
            load_test_tier_manifest(path).modules,
            (
                ("tests.architecture.synthetic.test_one", "architecture"),
                ("tests.unit.synthetic.test_one", "unit"),
            ),
        )

    def test_fragment_names_are_explicit_local_sorted_and_unique(self) -> None:
        path = self.fixture()
        original = path.read_text(encoding="utf-8")
        for value in (
            "[]",
            '"test-modules-unit.toml"',
            "[12]",
            '["../test-modules-unit.toml"]',
            '["/test-modules-unit.toml"]',
            '["test-modules-*.toml"]',
            '["test-modules-unit.toml", "test-modules-unit.toml"]',
            '["test-modules-unit.toml", "test-modules-architecture.toml"]',
        ):
            with self.subTest(value=value):
                path.write_text(
                    original.replace("['test-modules-unit.toml']", value), encoding="utf-8"
                )
                with self.assertRaises(TestTierManifestError):
                    load_test_tier_manifest(path)

    def test_missing_directory_and_symlink_fragments_are_rejected(self) -> None:
        path = self.fixture()
        fragment = path.parent / "test-modules-unit.toml"
        fragment.unlink()
        with self.assertRaises(TestTierManifestError):
            load_test_tier_manifest(path)
        fragment.mkdir()
        with self.assertRaises(TestTierManifestError):
            load_test_tier_manifest(path)
        fragment.rmdir()
        fragment.symlink_to(path)
        with self.assertRaises(TestTierManifestError):
            load_test_tier_manifest(path)

    def test_fragment_shape_order_and_duplicate_keys_are_rejected(self) -> None:
        path = self.fixture()
        fragment = path.parent / "test-modules-unit.toml"
        for content in (
            "[other]\n",
            "modules = []\n",
            "[modules]\n",
            '[modules]\n"tests.unit.synthetic.test_one" = "unknown"\n',
            '[modules]\n"tests.unit.synthetic.test_one" = "unit"\n[other]\n',
            '[modules]\n"tests.unit.synthetic.test_one" = "unit"\n'
            '"tests.unit.synthetic.test_one" = "unit"\n',
            '[modules]\n"tests.unit.synthetic.test_two" = "unit"\n'
            '"tests.unit.synthetic.test_one" = "unit"\n',
        ):
            with self.subTest(content=content):
                fragment.write_text(content, encoding="utf-8")
                with self.assertRaises(TestTierManifestError):
                    load_test_tier_manifest(path)

        path.write_text(
            'schema_version = 5\nlive_test_id = "tests.integration.synthetic.test_live.Case.test_live"\n'
            'module_files = ["test-modules-unit.toml"]\n[fast_support]\n',
            encoding="utf-8",
        )
        heading = '[modules]\n"tests.unit.synthetic.test_new" = "unit"\n"tests.unit.synthetic.test_one" = '
        for value in (
            '{category = "unit", parallel = 1}',
            '{category = "unit", parallel = false}',
            '{category = "unit", parallel = true, other = true}',
            '{category = "system", parallel = true}',
        ):
            fragment.write_text(heading + value, encoding="utf-8")
            with self.subTest(value=value), self.assertRaises(TestTierManifestError):
                load_test_tier_manifest(path)
        fragment.write_text(heading + '{category = "unit", parallel = true}', encoding="utf-8")
        self.assertEqual(
            load_test_tier_manifest(path).parallel_modules, {"tests.unit.synthetic.test_one"}
        )

    def test_cross_fragment_duplicate_assignments_are_rejected(self) -> None:
        path = self.fixture(("test-modules-architecture.toml", "test-modules-unit.toml"))
        with self.assertRaisesRegex(TestTierManifestError, "duplicate assignments"):
            load_test_tier_manifest(path)

    def test_undeclared_fragment_is_not_discovered(self) -> None:
        path = self.fixture()
        (path.parent / "test-modules-extra.toml").write_text("invalid TOML", encoding="utf-8")
        self.assertEqual(
            load_test_tier_manifest(path).modules, (("tests.unit.synthetic.test_one", "unit"),)
        )


if __name__ == "__main__":
    unittest.main()
