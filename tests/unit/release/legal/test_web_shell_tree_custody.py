from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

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
