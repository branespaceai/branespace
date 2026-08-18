from __future__ import annotations

import json
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.test_compatibility_lock import (
    ACCEPTANCE_PROCEDURES_PATH,
    _lock_fixture,
    _materialize_bundle,
)
from tools import compatibility_bundle_inventory as inventory_tool
from tools import compatibility_lock as compatibility_tool
from tools.compatibility_lock import (
    LOCK_FILENAME,
    SCHEMA_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    catalog_tree_sha256,
    load_acceptance_procedures,
    load_compatibility_lock,
    verify_bundle,
)
from tools.release_support import bundle as release_bundle


class CompatibilityLockTests(unittest.TestCase):
    def test_core_catalog_stages_and_lock_correlates_both_provider_plugins(self) -> None:
        self.assertEqual(
            release_bundle.CORE_LOCKED_PLUGIN_ROLES,
            {
                "provider.ollama": "ollama",
                "provider.public_text_link_filter": "public_text_link_filter",
            },
        )
        self.assertIn(
            (
                "provider.public_text_link_filter",
                "ai.branespace.provider.public_text_link_filter",
            ),
            release_bundle.CORE_CATALOG_PLUGINS,
        )

    def test_response_transform_release_coordinates_are_mandatory_and_correlated(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        plugins = schema["properties"]["plugins"]
        self.assertIn("public_text_link_filter", plugins["required"])
        self.assertEqual(
            plugins["properties"]["public_text_link_filter"]["allOf"][1]["properties"]["plugin_id"][
                "const"
            ],
            "ai.branespace.provider.public_text_link_filter",
        )
        sidecars = schema["properties"]["provider_sidecars"]
        self.assertIn("sequential_response_transform", sidecars["required"])
        transform_role = schema["$defs"]["sequential_response_transform_sidecar_role"]
        self.assertEqual(
            transform_role["properties"]["provider_id"]["const"],
            "ai.branespace.provider.public_text_link_filter.default",
        )
        self.assertEqual(
            (
                transform_role["properties"]["steward_plugin_id"]["const"],
                transform_role["properties"]["contract_id"]["const"],
                transform_role["properties"]["contract_digest"]["const"],
            ),
            compatibility_tool.EXPECTED_FIXED_SIDECAR_CONTRACTS["sequential_response_transform"],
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
    def test_procedure_python_prefixes_fail_closed_when_missing_or_reordered(self) -> None:
        procedures = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)["procedures"]
        for gate_id in ("core_non_live_test_suite", "four_role_cli_live"):
            for replacement in ("-B", "-S -I -B", "-I -B -S"):
                with self.subTest(gate_id=gate_id, replacement=replacement):
                    procedure = dict(procedures[gate_id])
                    procedure["command_template"] = procedure["command_template"].replace(
                        "-I -S -B",
                        replacement,
                        1,
                    )
                    with self.assertRaisesRegex(CompatibilityLockError, "isolation"):
                        compatibility_tool._validate_procedure_command(procedure)

        ordinary = procedures["architecture_contracts"]
        for replacement in ("", "-I -S -B", "-S -B"):
            with self.subTest(ordinary_replacement=replacement):
                procedure = dict(ordinary)
                procedure["command_template"] = procedure["command_template"].replace(
                    " -B ",
                    f" {replacement} ",
                    1,
                )
                with self.assertRaisesRegex(CompatibilityLockError, "exact -B prefix"):
                    compatibility_tool._validate_procedure_command(procedure)

        zero_skip = procedures["cli_control_matrix"]
        mutations = (
            zero_skip["command_template"].replace("-I -B", "-B", 1),
            zero_skip["command_template"].replace("-I -B", "-I -S -B", 1),
            zero_skip["command_template"].replace("--expected-tests 14", "--expected-tests 0", 1),
            zero_skip["command_template"].replace(
                "tools/release_zero_skip_unittest.py",
                "/qualified/other/tools/release_zero_skip_unittest.py",
                1,
            ),
        )
        for command in mutations:
            with self.subTest(zero_skip_command=command):
                procedure = dict(zero_skip)
                procedure["command_template"] = command
                with self.assertRaisesRegex(CompatibilityLockError, "zero-skip"):
                    compatibility_tool._validate_procedure_command(procedure)

    def test_descriptor_scan_detects_file_and_directory_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            target = root / "docs/release/0.1.0rc1-support-envelope.md"
            target_inode = target.stat().st_ino
            original = inventory_tool._descriptor_bytes
            replaced = False

            def replace_after_read(descriptor: int, status: os.stat_result) -> bytes:
                nonlocal replaced
                contents = original(descriptor, status)
                if not replaced and status.st_ino == target_inode:
                    replaced = True
                    target.rename(root / "docs/release/displaced-support-envelope")
                    target.write_bytes(contents)
                    os.chmod(target, 0o600)
                return contents

            with (
                patch.object(
                    inventory_tool,
                    "_descriptor_bytes",
                    side_effect=replace_after_read,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "file changed"),
            ):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            target = root / "catalogs/memory"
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
                result = original(
                    descriptor,
                    relative=relative,
                    state=state,
                    is_root=is_root,
                )
                if not replaced and relative.as_posix() == "catalogs/memory":
                    replaced = True
                    target.rename(root / "catalogs/displaced-memory")
                    target.mkdir(mode=0o700)
                return result

            with (
                patch.object(
                    inventory_tool,
                    "_scan_directory",
                    side_effect=replace_after_scan,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "directory changed"),
            ):
                verify_bundle(root)

    def test_descriptor_scan_detects_mode_races_and_root_rebinding(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            target = root / "docs/release/0.1.0rc1-support-envelope.md"
            target_inode = target.stat().st_ino
            original = inventory_tool._descriptor_bytes
            changed = False

            def change_file_mode(descriptor: int, status: os.stat_result) -> bytes:
                nonlocal changed
                contents = original(descriptor, status)
                if not changed and status.st_ino == target_inode:
                    changed = True
                    os.chmod(target, 0o640)
                return contents

            with (
                patch.object(
                    inventory_tool,
                    "_descriptor_bytes",
                    side_effect=change_file_mode,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "file changed"),
            ):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _materialize_bundle(root)
            target = root / "catalogs/memory"
            target_inode = target.stat().st_ino
            original = inventory_tool._directory_names
            target_lists = 0

            def change_directory_mode(descriptor: int) -> tuple[str, ...]:
                nonlocal target_lists
                names = original(descriptor)
                if os.fstat(descriptor).st_ino == target_inode:
                    target_lists += 1
                    if target_lists == 2:
                        os.chmod(target, 0o750)
                return names

            with (
                patch.object(
                    inventory_tool,
                    "_directory_names",
                    side_effect=change_directory_mode,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "directory changed"),
            ):
                verify_bundle(root)

        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary).resolve()
            root = parent / "bundle"
            root.mkdir(mode=0o700)
            _materialize_bundle(root)
            original = inventory_tool._scan_directory
            swapped = False

            def swap_root_after_scan(
                descriptor: int,
                *,
                relative: PurePosixPath,
                state: inventory_tool._ScanState,
                is_root: bool,
            ) -> inventory_tool.TreeEntry:
                nonlocal swapped
                result = original(
                    descriptor,
                    relative=relative,
                    state=state,
                    is_root=is_root,
                )
                if is_root and not swapped:
                    swapped = True
                    root.rename(parent / "displaced-bundle")
                    root.mkdir(mode=0o700)
                return result

            with (
                patch.object(
                    inventory_tool,
                    "_scan_directory",
                    side_effect=swap_root_after_scan,
                ),
                self.assertRaisesRegex(CompatibilityLockError, "root binding"),
            ):
                verify_bundle(root)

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
