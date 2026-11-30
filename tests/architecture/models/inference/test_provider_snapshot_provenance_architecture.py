from __future__ import annotations

import ast
import hashlib
import json
import stat
import tomllib
import unittest
from pathlib import Path

from tests.support.architecture.paths import PACKAGE_ROOT, PROJECT_ROOT
from tools.compatibility import provider_snapshot_provenance as provenance


def _provider_execution_references(source: str) -> tuple[str, ...]:
    """Inert snapshot roles are data; provider imports and execution are forbidden."""
    tree = ast.parse(source)
    forbidden_modules = ("tests", "openai_provider", "ollama_provider", "importlib")
    findings = []
    for node in ast.walk(tree):
        imports = ()
        if isinstance(node, ast.Import):
            imports = tuple(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports = (node.module,)
        for name in imports:
            if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden_modules):
                findings.append(f"import {name}")
        if isinstance(node, ast.Call):
            name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else node.func.attr
                if isinstance(node.func, ast.Attribute)
                else None
            )
            if name in {
                "__import__",
                "eval",
                "exec",
                "exec_module",
                "load_module",
                "run_runtime_entrypoint",
            }:
                findings.append(f"call {name}")
            elif isinstance(node.func, ast.Name) and name == "compile":
                findings.append("call compile")
    return tuple(findings)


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
        source = tool_path.read_text(encoding="utf-8")
        self.assertEqual(_provider_execution_references(source), ())

    def test_inert_provider_roles_cannot_hide_import_or_execution(self) -> None:
        metadata = 'source_role = "openai_provider"\nartifact = "ollama_provider.py"\n'
        self.assertEqual(_provider_execution_references(metadata), ())
        for statement in (
            "import openai_provider as implementation",
            "from ollama_provider import register",
            "from tests.fixtures import provider",
            "from importlib import import_module",
            "__import__('openai_provider')",
            "exec(artifact)",
            "eval(artifact)",
            "compile(artifact, '<provider>', 'exec')",
            "loader.exec_module(module)",
            "loader.load_module(name)",
            "runtime.run_runtime_entrypoint()",
        ):
            with self.subTest(statement=statement):
                self.assertTrue(_provider_execution_references(metadata + statement))

    def test_provider_snapshot_style_exceptions_are_exact_provenance_files(self) -> None:
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        ruff = pyproject["tool"]["ruff"]
        declared = set()
        for name in provenance.SNAPSHOT_NAMES:
            record = PROJECT_ROOT / provenance.PROVENANCE_RELATIVE_ROOT / f"{name}.json"
            fixture = json.loads(record.read_bytes())["fixture"]
            declared.update(f"{fixture['root']}/{item['path']}" for item in fixture["files"])
        ignores = ruff["lint"]["per-file-ignores"]
        self.assertLessEqual(set(ignores), declared)
        self.assertTrue(all(set(rules) <= {"I001", "E501"} for rules in ignores.values()))
        # The independent MCP interoperability fixture also preserves exact upstream bytes.
        mcp = Path("tests/fixtures/plugin_catalog/connections/provider.mcp/branespace_mcp_http.py")
        receipt = json.loads((PROJECT_ROOT / mcp.parent / "SOURCE.json").read_bytes())
        self.assertEqual(receipt["repository"], "provider.mcp")
        self.assertEqual(
            [entry["sha256"] for entry in receipt["files"] if entry["path"] == mcp.name],
            [hashlib.sha256((PROJECT_ROOT / mcp).read_bytes()).hexdigest()],
        )
        self.assertLessEqual(set(ruff["format"]["exclude"]), declared | {mcp.as_posix()})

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
