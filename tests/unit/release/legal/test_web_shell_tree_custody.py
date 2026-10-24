from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.unit.release.legal.test_web_shell_legal import _add_package
from tools.web_shell.legal.web_shell_legal_cache import (
    MAX_PACKAGE_BYTES,
    capture_authenticated_tarball,
)
from tools.web_shell.legal.web_shell_legal_inventory import _validate_installed_package
from tools.web_shell.legal.web_shell_legal_support import (
    MAX_INPUT_FILE_BYTES,
    MAX_TREE_BYTES,
    CaptureBudget,
    LegalInputError,
    capture_tree,
)


class WebShellTreeCustodyTests(unittest.TestCase):
    def test_large_native_tool_keeps_document_default_and_explicit_tree_bound(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            (root / "bin").mkdir()
            node = root / "bin/node"
            size = MAX_INPUT_FILE_BYTES + 1
            with node.open("wb") as stream:
                stream.truncate(size)
            with self.assertRaisesRegex(LegalInputError, "oversized"):
                capture_tree(root, role="legal input")
            captured = capture_tree(
                root, role="Node distribution", maximum_file_bytes=MAX_TREE_BYTES
            )
            self.assertEqual(captured.total_bytes, size)
            self.assertEqual(captured.files[0].path, "bin/node")
            self.assertEqual(captured.retained, {})
            with self.assertRaisesRegex(LegalInputError, "oversized"):
                capture_tree(root, role="bounded Node", maximum_file_bytes=size - 1)

    def test_larger_file_budget_does_not_change_digest_or_total_budget(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            (root / "node").write_bytes(b"native tool")
            original = capture_tree(root, role="original")
            larger = capture_tree(root, role="larger", maximum_file_bytes=MAX_TREE_BYTES)
            self.assertEqual(original, larger)
            with self.assertRaises(LegalInputError):
                capture_tree(
                    root,
                    role="bounded total",
                    maximum_file_bytes=MAX_TREE_BYTES,
                    budget=CaptureBudget(maximum_bytes=3),
                )

    def test_larger_budget_still_rejects_aliases(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            node = root / "node"
            node.write_bytes(b"native tool")
            alias = root / "alias"
            for kind in ("symlink", "hardlink"):
                with self.subTest(kind=kind):
                    if kind == "symlink":
                        alias.symlink_to(node.name)
                    else:
                        os.link(node, alias)
                    with self.assertRaises(LegalInputError):
                        capture_tree(
                            root, role="Node distribution", maximum_file_bytes=MAX_TREE_BYTES
                        )
                    alias.unlink()

    def test_file_budget_cannot_be_unbounded(self) -> None:
        with TemporaryDirectory() as raw:
            for maximum in (0, -1, True, MAX_TREE_BYTES + 1):
                with self.subTest(maximum=maximum), self.assertRaises(LegalInputError):
                    capture_tree(Path(raw).resolve(), role="invalid", maximum_file_bytes=maximum)

    def test_installed_native_package_matches_archive_above_document_limit(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            cache, modules = root / "cache", root / "node_modules"
            package = _add_package(
                cache,
                modules,
                name="native-fixture",
                version="1.0.0",
                license_id="MIT",
                files={"binding.node": b"N" * (MAX_INPUT_FILE_BYTES + 1)},
            )
            archive = capture_authenticated_tarball(
                cache,
                integrity=package["entry"]["integrity"],
                role="native package",
                retain=lambda _path: False,
            )

            def validate(budget=None):
                return _validate_installed_package(
                    modules,
                    "node_modules/native-fixture",
                    archive,
                    name="native-fixture",
                    version="1.0.0",
                    scope="build-only",
                    budget=budget or CaptureBudget(),
                    seen_inodes=set(),
                )

            observed = validate()
            self.assertEqual(observed["tree_sha256"], archive.tree_sha256)
            self.assertGreater(observed["total_bytes"], MAX_INPUT_FILE_BYTES)
            with self.assertRaisesRegex(LegalInputError, "bounded file inventory"):
                validate(CaptureBudget(maximum_bytes=MAX_INPUT_FILE_BYTES))
            with (modules / "native-fixture/binding.node").open("r+b") as stream:
                stream.write(b"X")
            with self.assertRaisesRegex(LegalInputError, "differs from authenticated tarball"):
                validate()

    def test_installed_native_package_retains_its_archive_member_limit(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            cache, modules = root / "cache", root / "node_modules"
            package = _add_package(
                cache,
                modules,
                name="native-fixture",
                version="1.0.0",
                license_id="MIT",
                files={"binding.node": b"native"},
            )
            archive = capture_authenticated_tarball(
                cache,
                integrity=package["entry"]["integrity"],
                role="native package",
                retain=lambda _path: False,
            )
            with (modules / "native-fixture/binding.node").open("wb") as stream:
                stream.truncate(MAX_PACKAGE_BYTES + 1)
            with self.assertRaisesRegex(LegalInputError, "oversized file.*limit"):
                _validate_installed_package(
                    modules,
                    "node_modules/native-fixture",
                    archive,
                    name="native-fixture",
                    version="1.0.0",
                    scope="build-only",
                    budget=CaptureBudget(),
                    seen_inodes=set(),
                )
