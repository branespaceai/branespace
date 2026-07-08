from __future__ import annotations

import compileall
import unittest
from pathlib import Path


class PythonSyntaxTests(unittest.TestCase):
    def test_branespace_package_compiles(self) -> None:
        package_root = Path(__file__).resolve().parents[1] / "branespace"

        self.assertTrue(compileall.compile_dir(str(package_root), quiet=1, force=True))


if __name__ == "__main__":
    unittest.main()
