from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.compatibility.test_compatibility_lock import (
    ACCEPTANCE_PROCEDURES_PATH,
    _bundle,
    _change_after_listing,
    _lock_fixture,
    _materialize_bundle,
)
from tools.compatibility import compatibility_bundle_inventory as inventory_tool
from tools.compatibility import compatibility_lock as compatibility_tool
from tools.compatibility.compatibility_lock import (
    LOCK_FILENAME,
    SCHEMA_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    catalog_tree_sha256,
    load_acceptance_procedures,
    load_compatibility_lock,
    verify_bundle,
)
from tools.release_gate_runner.publication import direct_evidence_bytes, validate_direct_contents
from tools.release_support import bundle as release_bundle
from tools.release_support.identity import ReleaseValidationError


class CompatibilityLockTests(unittest.TestCase):
    def test_provider_plugins_have_independent_source_and_catalog_roles(self) -> None:
        steward_directories = (
            "core.agent_runtime",
            "core.artifacts",
            "core.computer_resources",
            "core.context_assembly",
            "core.conversations",
            "core.domain_records",
            "core.memory",
            "core.models",
            "core.relevance",
            "core.remote_tool_catalog_caller",
            "core.settings",
            "core.spatial_semantics",
            "core.tools",
        )
        plugins_root = compatibility_tool.REPOSITORY_ROOT / "plugins"
        manifests = tuple(
            (directory, json.loads((plugins_root / directory / "plugin.json").read_bytes())["id"])
            for directory in steward_directories
        )
        self.assertEqual(release_bundle.CORE_CATALOG_PLUGINS, manifests)
        stable_schema = SCHEMA_PATH.parent / "0.1.0" / SCHEMA_PATH.name
        schema = json.loads(stable_schema.read_bytes())
        source_pins = json.loads(stable_schema.with_name("source-pins-v1.schema.json").read_bytes())
        self.assertEqual(
            schema["properties"]["source_pins"], {"$ref": "source-pins-v1.schema.json"}
        )
        self.assertEqual(
            source_pins["required"],
            [
                "core",
                "ollama_provider",
                "openai_provider",
                "public_text_link_filter",
                "agentic_engine",
                "memory",
                "macos_computer_resource",
                "spatial_local_lexical",
            ],
        )
        for provider in (
            "ollama_provider",
            "openai_provider",
            "public_text_link_filter",
            "spatial_local_lexical",
        ):
            self.assertIn(provider, schema["properties"]["catalogs"]["required"])

    def test_external_provider_release_coordinates_are_mandatory_and_correlated(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        plugins = schema["properties"]["plugins"]
        self.assertIn("openai", plugins["required"])
        self.assertEqual(
            plugins["properties"]["openai"]["allOf"][1]["properties"]["plugin_id"]["const"],
            "ai.branespace.provider.openai",
        )
        sidecars = schema["properties"]["provider_sidecars"]
        for plugin, plugin_id, sidecar, provider_id in (
            (
                "public_text_link_filter",
                "ai.branespace.provider.public_text_link_filter",
                "sequential_response_transform",
                "ai.branespace.provider.public_text_link_filter.default",
            ),
            (
                "spatial_local_lexical",
                "ai.branespace.spatial.local_lexical",
                "spatial_semantic_neighborhood_rank",
                "ai.branespace.spatial.local_lexical.default",
            ),
        ):
            self.assertIn(plugin, plugins["required"])
            record = plugins["properties"][plugin]["allOf"][1]["properties"]
            self.assertEqual(record["plugin_id"]["const"], plugin_id)
            self.assertIn(sidecar, sidecars["required"])
            role = schema["$defs"][f"{sidecar}_sidecar_role"]["properties"]
            self.assertEqual(role["provider_id"]["const"], provider_id)
            self.assertEqual(
                (
                    role["steward_plugin_id"]["const"],
                    role["contract_id"]["const"],
                    role["contract_digest"]["const"],
                ),
                compatibility_tool.EXPECTED_FIXED_SIDECAR_CONTRACTS[sidecar],
            )

        wrong_fields = {
            "wrong_sidecar_plugin": ("provider_plugin_id", "ai.branespace.provider.ollama"),
            "wrong_steward": ("steward_plugin_id", "ai.branespace.core.models"),
            "wrong_contract": (
                "contract_id",
                "agent.run.sequential.response.transform.public_text.v2",
            ),
            "wrong_contract_digest": ("contract_digest", "sha256:" + "0" * 64),
        }
        for mutation in ("missing_plugin", "missing_sidecar", *wrong_fields):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / LOCK_FILENAME
                lock = _lock_fixture()
                if mutation == "missing_plugin":
                    del lock["plugins"]["public_text_link_filter"]
                elif mutation == "missing_sidecar":
                    del lock["provider_sidecars"]["sequential_response_transform"]
                else:
                    field, value = wrong_fields[mutation]
                    lock["provider_sidecars"]["sequential_response_transform"][field] = value
                    with self.assertRaises(CompatibilityLockError):
                        compatibility_tool._validate_release_correlations(lock)
                path.write_bytes(canonical_json_bytes(lock))

                with self.assertRaises(CompatibilityLockError):
                    load_compatibility_lock(path)


class CompatibilityBundleInventoryTests(unittest.TestCase):
    def test_first_stable_non_live_procedure_refuses_scope_or_identity_substitution(self) -> None:
        directory = compatibility_tool.REPOSITORY_ROOT / "docs/release/qualification"
        registry = load_acceptance_procedures(directory / "0.1.0-acceptance-procedures.json")
        historical = load_acceptance_procedures(directory / "0.1.0rc1-acceptance-procedures.json")
        gate = "core_non_live_test_suite"
        procedure = registry["procedures"][gate]
        old = historical["procedures"][gate]
        self.assertEqual(old["procedure_id"], f"branespace.release.gate.{gate}.v1")
        self.assertEqual(procedure["procedure_id"], f"branespace.release.gate.{gate}.v2")
        self.assertEqual(
            procedure["command_template"],
            old["command_template"] + " --scope first-stable-blocking",
        )
        for document, changes in (
            (registry, old),
            (historical, procedure),
            (registry, {"command_template": old["command_template"]}),
            (
                registry,
                {"command_template": old["command_template"] + " --scope first-stable-remaining"},
            ),
            (registry, {"command_template": procedure["command_template"] + " --scope full"}),
            (registry, {"working_directory_role": "memory"}),
            (registry, {"evidence_source": "four_role_derived"}),
        ):
            with self.subTest(release=document["release_version"], changes=changes):
                mutated = copy.deepcopy(document)
                mutated["procedures"][gate].update(changes)
                with self.assertRaises(CompatibilityLockError):
                    compatibility_tool.validate_acceptance_procedures_bytes(
                        canonical_json_bytes(mutated)
                    )

        lock = _lock_fixture()
        lock["release"]["version"] = "0.1.0"
        raw = direct_evidence_bytes(
            gate_id=gate,
            procedure=procedure,
            lock=lock,
            started_at_utc="2026-12-01T10:00:00Z",
            completed_at_utc="2026-12-01T10:05:00Z",
            final_inventory=None,
        )

        def validate(contents: bytes) -> None:
            validate_direct_contents(
                contents, gate_id=gate, lock=lock, procedures=registry, final_inventory=None
            )

        validate(raw)
        misleading = json.loads(raw)
        misleading["summary"] = old["required_assertion"]
        with self.assertRaises(ReleaseValidationError):
            validate(canonical_json_bytes(misleading))

    def test_external_catalog_manifest_must_be_nested_under_plugin_directory(self) -> None:
        manifest = canonical_json_bytes(
            {
                "id": "ai.branespace.spatial.local_lexical",
                "version": "test",
            }
        )
        with self.assertRaisesRegex(CompatibilityLockError, "plugin topology"):
            compatibility_tool._validate_manifest_whitelist_catalog(
                {"plugin.json": manifest},
                expected_directories=("spatial.local_lexical",),
            )

    def test_procedure_python_prefixes_fail_closed_when_missing_or_reordered(self) -> None:
        registry = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
        procedures = registry["procedures"]

        def changed(gate: str, original: str, replacement: str) -> dict:
            procedure = dict(procedures[gate])
            procedure["command_template"] = procedure["command_template"].replace(
                original, replacement, 1
            )
            return procedure

        for gate_id in (
            "core_non_live_test_suite",
            "four_role_cli_live",
            "plugin_boundaries",
        ):
            for replacement in ("-B", "-S -I -B", "-I -B -S"):
                with self.subTest(gate_id=gate_id, replacement=replacement):
                    procedure = changed(gate_id, "-I -S -B", replacement)
                    with self.assertRaises(CompatibilityLockError):
                        compatibility_tool._validate_procedure_command(procedure)

        for replacement in ("", "-I -S -B", "-S -B"):
            with self.subTest(ordinary_replacement=replacement):
                procedure = changed("architecture_contracts", " -B ", f" {replacement} ")
                with self.assertRaisesRegex(CompatibilityLockError, "exact -B prefix"):
                    compatibility_tool._validate_procedure_command(procedure)

        isolation = (("-I -B", "-B"), ("-I -B", "-I -S -B"))
        for before, after in (
            *isolation,
            ("--expected-tests 15", "--expected-tests 0"),
            (
                "tools/core_release/release_zero_skip_unittest.py",
                "/qualified/other/tools/core_release/release_zero_skip_unittest.py",
            ),
        ):
            procedure = changed("cli_control_matrix", before, after)
            with (
                self.subTest(zero_skip_command=procedure["command_template"]),
                self.assertRaisesRegex(CompatibilityLockError, "zero-skip"),
            ):
                compatibility_tool._validate_procedure_command(procedure)

        for gate_id in ("ollama_provider_test_suite", "openai_provider_test_suite"):
            for before, after in (
                *isolation,
                ("scripts/verify.py", "scripts/other.py"),
                ("--installed-core", "--source-core"),
            ):
                command = changed(gate_id, before, after)["command_template"]
                with self.subTest(gate_id=gate_id, provider_command=command):
                    mutated = copy.deepcopy(registry)
                    mutated["procedures"][gate_id]["command_template"] = command
                    with self.assertRaises(CompatibilityLockError):
                        compatibility_tool.validate_acceptance_procedures_bytes(
                            canonical_json_bytes(mutated)
                        )

    def _assert_file_race(self, mutate: Callable[[Path, bytes], None]) -> None:
        with _bundle() as root:
            target = root / "docs/release/0.1.0rc1-support-envelope.md"
            target_inode = target.stat().st_ino
            original = inventory_tool._descriptor_bytes
            replaced = False

            def replace_after_read(descriptor: int, status: os.stat_result) -> bytes:
                nonlocal replaced
                contents = original(descriptor, status)
                if not replaced and status.st_ino == target_inode:
                    replaced = True
                    mutate(target, contents)
                return contents

            with (
                patch.object(inventory_tool, "_descriptor_bytes", side_effect=replace_after_read),
                self.assertRaisesRegex(CompatibilityLockError, "file changed"),
            ):
                verify_bundle(root)

    def _assert_directory_swap(self, root: Path, target: Path, error: str) -> None:
        original = inventory_tool._scan_directory
        replaced = False

        def replace_after_scan(
            descriptor: int,
            *,
            relative: PurePosixPath,
            state: inventory_tool._ScanState,
            is_root: bool,
        ) -> inventory_tool.TreeEntry:
            nonlocal replaced
            result = original(descriptor, relative=relative, state=state, is_root=is_root)
            matches = is_root if target == root else root / relative == target
            if matches and not replaced:
                replaced = True
                target.rename(target.with_name(f"displaced-{target.name}"))
                target.mkdir(mode=0o700)
            return result

        with (
            patch.object(inventory_tool, "_scan_directory", side_effect=replace_after_scan),
            self.assertRaisesRegex(CompatibilityLockError, error),
        ):
            verify_bundle(root)

    def test_descriptor_scan_detects_file_and_directory_replacement(self) -> None:
        def replace(target: Path, contents: bytes) -> None:
            target.rename(target.with_name("displaced-support-envelope"))
            target.write_bytes(contents)
            os.chmod(target, 0o600)

        self._assert_file_race(replace)
        with _bundle() as root:
            self._assert_directory_swap(root, root / "catalogs/memory", "directory changed")

    def test_descriptor_scan_detects_mode_races_and_root_rebinding(self) -> None:
        self._assert_file_race(lambda target, _: os.chmod(target, 0o640))
        with _bundle() as root:
            target = root / "catalogs/memory"
            with (
                _change_after_listing(target, 2, lambda: os.chmod(target, 0o750)),
                self.assertRaisesRegex(CompatibilityLockError, "directory changed"),
            ):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary).resolve()
            root = parent / "bundle"
            root.mkdir(mode=0o700)
            _materialize_bundle(root)
            self._assert_directory_swap(root, root, "root binding")

    def test_descriptor_scan_rejects_aliases_specials_and_path_collisions(self) -> None:
        for attack in ("symlink", "hardlink", "fifo", "casefold", "unicode"):
            with self.subTest(attack=attack), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                plugin = root / "plugin.json"
                plugin.write_bytes(b'[{"not":"important"}]\n')
                os.chmod(plugin, 0o600)
                if attack == "symlink":
                    (root / "alias").symlink_to(plugin)
                elif attack == "hardlink":
                    os.link(plugin, root / "hardlink")
                elif attack == "fifo":
                    os.mkfifo(root / "fifo", mode=0o600)
                elif attack == "casefold":
                    original = inventory_tool._directory_names

                    def colliding_names(
                        descriptor: int,
                        original_names: Callable[[int], tuple[str, ...]] = original,
                    ) -> tuple[str, ...]:
                        return (*original_names(descriptor), "PLUGIN.JSON")

                    with (
                        patch.object(
                            inventory_tool,
                            "_directory_names",
                            side_effect=colliding_names,
                        ),
                        self.assertRaisesRegex(CompatibilityLockError, "spelling collision"),
                    ):
                        catalog_tree_sha256(root)
                    continue
                else:
                    (root / "e\N{COMBINING ACUTE ACCENT}").write_bytes(b"unicode\n")
                    os.chmod(root / "e\N{COMBINING ACUTE ACCENT}", 0o600)
                os.chmod(root, 0o700)

                with self.assertRaises(CompatibilityLockError):
                    catalog_tree_sha256(root)


if __name__ == "__main__":
    unittest.main()
