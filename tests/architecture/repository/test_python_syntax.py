from __future__ import annotations

import compileall
import unittest

from tools.repository_paths import REPOSITORY_ROOT


class PythonSyntaxTests(unittest.TestCase):
    def test_branespace_package_compiles(self) -> None:
        package_root = REPOSITORY_ROOT / "branespace"

        self.assertTrue(compileall.compile_dir(str(package_root), quiet=1, force=True))


if __name__ == "__main__":
    unittest.main()
