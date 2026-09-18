from __future__ import annotations

import unittest
from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT


class PythonSyntaxTests(unittest.TestCase):
    def test_branespace_package_compiles(self) -> None:
        package_root = REPOSITORY_ROOT / "branespace"
        bytecode_before = _bytecode_cache_inventory(package_root)
        sources = sorted(package_root.rglob("*.py"))

        self.assertTrue(sources)
        for source in sources:
            compile(
                source.read_bytes(),
                str(source.relative_to(REPOSITORY_ROOT)),
                "exec",
                dont_inherit=True,
            )

        self.assertEqual(_bytecode_cache_inventory(package_root), bytecode_before)


def _bytecode_cache_inventory(package_root: Path) -> tuple[str, ...]:
    return tuple(
        sorted(
            path.relative_to(package_root).as_posix()
            for path in package_root.rglob("*")
            if path.suffix == ".pyc" or "__pycache__" in path.parts
        )
    )


if __name__ == "__main__":
    unittest.main()
