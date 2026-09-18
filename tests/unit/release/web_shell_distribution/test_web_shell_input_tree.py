from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution.web_shell_input_tree import capture_web_shell_input_tree


class WebShellInputTreeTests(unittest.TestCase):
    def test_capture_is_stable_and_binds_empty_directories(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            (root / "content").mkdir()
            (root / "content/item").write_bytes(b"exact input\n")
            first = capture_web_shell_input_tree(root)
            self.assertEqual(first, capture_web_shell_input_tree(root))
            (root / "empty").mkdir()
            self.assertNotEqual(first, capture_web_shell_input_tree(root))

    def test_symlink_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            target = root / "target"
            target.mkdir()
            (target / "item").write_bytes(b"exact input\n")
            (root / "alias").symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe directory"):
                capture_web_shell_input_tree(root)

    def test_external_hard_link_alias_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            parent = Path(raw).resolve()
            root = parent / "cache"
            root.mkdir()
            outside = parent / "outside"
            outside.write_bytes(b"externally mutable input\n")
            os.link(outside, root / "alias")
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe file"):
                capture_web_shell_input_tree(root)


if __name__ == "__main__":
    unittest.main()
