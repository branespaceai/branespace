from __future__ import annotations

import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.test_compatibility_lock import (
    ACCEPTANCE_PROCEDURES_PATH,
    _materialize_bundle,
)
from tools import compatibility_bundle_inventory as inventory_tool
from tools import compatibility_lock as compatibility_tool
from tools.compatibility_lock import (
    CompatibilityLockError,
    catalog_tree_sha256,
    load_acceptance_procedures,
    verify_bundle,
)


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
