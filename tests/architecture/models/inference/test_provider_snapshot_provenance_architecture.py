from __future__ import annotations

import stat
import tomllib
import unittest
from pathlib import Path

from tests.support.architecture.import_references import imported_module_names
from tests.support.architecture.paths import PACKAGE_ROOT, PROJECT_ROOT
from tools.compatibility import provider_snapshot_provenance as provenance


class ProviderSnapshotProvenanceArchitectureTests(unittest.TestCase):
    def test_receipts_remain_test_only_and_outside_plugin_discovery(self) -> None:
        self.assertEqual(
            provenance.PROVENANCE_RELATIVE_ROOT,
            Path("tests/fixtures/plugin_catalog_provenance"),
        )
        self.assertEqual(
            provenance.PLUGIN_CATALOG_RELATIVE_ROOT,
            Path("tests/fixtures/plugin_catalog"),
        )
        self.assertEqual(
            provenance.SNAPSHOT_NAMES,
            ("provider.ollama", "provider.openai"),
        )
        self.assertEqual(
            {
                name: provenance.fixture_root_for_snapshot(name).as_posix()
                for name in provenance.SNAPSHOT_NAMES
            },
            {
                "provider.ollama": "tests/fixtures/plugin_catalog/provider.ollama",
                "provider.openai": "tests/fixtures/plugin_catalog/provider.openai",
            },
        )

        offenders = []
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            if "plugin_catalog_provenance" in path.read_text(
                encoding="utf-8",
                errors="strict",
            ):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))
        self.assertEqual(offenders, [])

    def test_verifier_does_not_import_or_execute_provider_implementation(self) -> None:
        tool_path = PROJECT_ROOT / "tools/compatibility/provider_snapshot_provenance.py"
        imports = imported_module_names(tool_path)
        source = tool_path.read_text(encoding="utf-8")

        self.assertFalse(any(name == "tests" or name.startswith("tests.") for name in imports))
        self.assertNotIn("openai_provider", source)
        self.assertNotIn("ollama_provider", source)
        self.assertNotIn("importlib", imports)
        self.assertNotIn("run_runtime_entrypoint", source)

    def test_byte_locked_openai_snapshot_has_one_exact_lint_context_exception(self) -> None:
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        self.assertEqual(
            pyproject["tool"]["ruff"]["lint"]["per-file-ignores"],
            {"tests/fixtures/plugin_catalog/provider.openai/openai_provider.py": ["I001"]},
        )

    def test_receipt_directory_can_contain_only_the_two_closed_sidecars(self) -> None:
        root = PROJECT_ROOT / provenance.PROVENANCE_RELATIVE_ROOT
        expected = {f"{name}.json" for name in provenance.SNAPSHOT_NAMES}
        self.assertTrue(root.is_dir())
        actual = {path.name for path in root.iterdir()}

        self.assertEqual(actual, expected)
        for path in root.iterdir():
            status = path.lstat()
            self.assertTrue(stat.S_ISREG(status.st_mode), path)
            self.assertEqual(stat.S_IMODE(status.st_mode), 0o644, path)


if __name__ == "__main__":
    unittest.main()
