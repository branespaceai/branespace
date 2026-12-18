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

        modules = manifest.modules
        first, second = modules[:2]
        live_module = next(
            name for name, _ in modules if manifest.live_test_id.startswith(f"{name}.")
        )
        wrong_live_category = tuple(
            (name, "unit" if name == live_module else category) for name, category in modules
        )
        for cause, changes in (
            ("missing", {"modules": modules[1:], "parallel_modules": eligible - {first[0]}}),
            (
                "stale",
                {
                    "modules": modules
                    + (("tests.unit.synthetic.test_stale_manifest_entry", "unit"),)
                },
            ),
            ("duplicate", {"modules": (first, *modules)}),
            ("unknown category", {"modules": ((first[0], "unknown"), *modules[1:])}),
            ("unsorted", {"modules": (second, first, *modules[2:])}),
            ("category mismatch", {"modules": wrong_live_category}),
            ("live outside integration", {"live_test_id": f"{first[0]}.Case.test_live"}),
            (
                "missing support",
                {"fast_support": (("tests.support.missing_test_tier_support", "contract"),)},
            ),
            ("retired hash lock", {"test_count": 1}),
        ):
            with self.subTest(cause=cause), self.assertRaises(TestTierManifestError):
                validate_manifest_structure(PROJECT_ROOT, replace(manifest, **changes))

        # The complete inventory passed above. Exercise each AST mutation on just its inputs.
        live_paths = {live_module: structure.module_paths[live_module]}
        live_only = replace(structure, module_paths=live_paths)
        live_remainder = manifest.live_test_id.removeprefix(f"{live_module}.")
        for suffix in ("MissingClass.test_missing", f"NonexistentOuter.{live_remainder}"):
            with (
                self.subTest(suffix=suffix),
                self.assertRaisesRegex(TestTierManifestError, "live_test_id"),
            ):
                validate_static_test_inventory(
                    replace(manifest, live_test_id=f"{live_module}.{suffix}"), live_only
                )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.py"
            pair = replace(structure, module_paths={**live_paths, first[0]: path})
            path.write_text("from __future__ import annotations\n", encoding="utf-8")
            with self.assertRaisesRegex(TestTierManifestError, "defines no test cases"):
                validate_static_test_inventory(manifest, pair)
            for source in (
                "def load_tests(*args): pass",
                "class Derived(Base): pass",
                "def outer():\n    async def test_nested(): pass",
            ):
                with self.subTest(source=source):
                    path.write_text(source, encoding="utf-8")
                    validate_static_test_inventory(manifest, pair)
            path.write_text(
                "import unittest\n"
                "class OllamaEmbeddingLiveSmokeTests(unittest.TestCase):\n"
                "    def test_qwen3_embedding_0_6b_renamed(self) -> None:\n"
                "        def test_qwen3_embedding_0_6b() -> None:\n"
                "            pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(TestTierManifestError, "live_test_id"):
                validate_static_test_inventory(
                    manifest, replace(structure, module_paths={live_module: path})
                )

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
        architecture = "tests.architecture.synthetic.test_architecture.Case.test_architecture"
        contract = "tests.contract.synthetic.test_contract.Case.test_contract"
        integration = "tests.integration.synthetic.test_integration.Case.test_integration"
        live = "tests.integration.synthetic.test_live.Case.test_live"
        system = "tests.system.synthetic.test_system.Case.test_system"
        unit = "tests.unit.synthetic.test_unit.Case.test_unit"
        ids = (architecture, contract, integration, live, system, unit)
        assignments = {
            identifier.split(".Case.")[0]: identifier.split(".")[1] for identifier in ids
        }
        structure = TestTierStructure(assignments=assignments, module_paths={}, fast_support={})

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
                test_count=len(test_ids), test_id_sha256=test_id_digest(test_ids)
            )

        manifest = TestTierManifest(
            schema_version=3,
            test_count=len(ids),
            test_id_sha256=test_id_digest(ids),
            live_test_id=live,
            lanes=(
                ("unit", expectation(unit)),
                ("contract", expectation(contract)),
                ("architecture", expectation(architecture)),
                ("fast", expectation(architecture, contract, unit)),
                ("integration", expectation(integration)),
                ("system", expectation(system)),
                ("extended", expectation(integration, system)),
                ("live", expectation(live)),
            ),
            fast_support=(),
            modules=tuple(sorted(assignments.items())),
        )
        lanes = validate_test_id_inventory(manifest, structure, ids)
        fast, extended, live_ids = (set(lanes[name]) for name in ("fast", "extended", "live"))
        self.assertFalse(fast & extended)
        self.assertFalse(fast & live_ids)
        self.assertFalse(extended & live_ids)
        self.assertEqual(fast | extended | live_ids, set(ids))

        selected_module = "tests.integration.synthetic.test_integration"
        split_manifest = replace(
            manifest,
            schema_version=4,
            first_stable_modules=(selected_module,),
            lanes=manifest.lanes
            + (
                ("first-stable-focused", expectation(integration)),
                ("first-stable-remaining", expectation(system)),
            ),
        )
        split = validate_test_id_inventory(split_manifest, structure, ids)
        self.assertEqual(split["first-stable-focused"], (integration,))
        self.assertEqual(split["first-stable-remaining"], (system,))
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
                    replace(split_manifest, first_stable_modules=modules), structure, ids
                )

        for name in ("first-stable-focused", "first-stable-remaining"):
            crossed = tuple(
                (key, expectation(architecture) if key == name else value)
                for key, value in split_manifest.lanes
            )
            with self.subTest(name=name), self.assertRaisesRegex(TestTierManifestError, name):
                validate_test_id_inventory(replace(split_manifest, lanes=crossed), structure, ids)

        for changes in (
            {"test_count": 7},
            {"test_id_sha256": "0" * 64},
            {"live_test_id": "test_live.Case.test_stale"},
        ):
            with self.subTest(changes=changes), self.assertRaises(TestTierManifestError):
                validate_test_id_inventory(replace(manifest, **changes), structure, ids)

        unit_index = LANES.index("unit")
        for change in ({"test_count": 2}, {"test_id_sha256": "0" * 64}):
            stale = list(manifest.lanes)
            stale[unit_index] = ("unit", replace(stale[unit_index][1], **change))
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(TestTierManifestError, "lane unit"),
            ):
                validate_test_id_inventory(replace(manifest, lanes=tuple(stale)), structure, ids)

        unlocked = replace(
            manifest, schema_version=5, lanes=(), test_count=None, test_id_sha256=None
        )
        self.assertEqual(validate_test_id_inventory(unlocked, structure, ids[::-1]), lanes)
        with self.assertRaisesRegex(TestTierManifestError, "unknown test category"):
            invalid = {**assignments, "tests.unit.synthetic.test_unit": "extended"}
            validate_test_id_inventory(unlocked, replace(structure, assignments=invalid), ids)
        with self.assertRaisesRegex(TestTierManifestError, "not unique"):
            validate_test_id_inventory(unlocked, structure, (*ids, unit))
        with self.assertRaisesRegex(TestTierManifestError, "exactly one"):
            validate_test_id_inventory(
                unlocked, structure, (*ids, "tests.unit.test_unknown.Case.test_x")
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
