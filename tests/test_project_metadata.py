from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ProjectMetadataTests(unittest.TestCase):
    def load_pyproject(self) -> dict[str, object]:
        return tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_project_requires_python_314(self) -> None:
        pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")

        self.assertIn('requires-python = ">=3.14,<3.15"', pyproject)

    def test_dev_dependencies_include_ruff(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        dev_dependencies = project["optional-dependencies"]["dev"]

        self.assertIn("ruff", dev_dependencies)

    def test_http_server_dependencies_are_optional_and_testable_in_dev(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        optional_dependencies = project["optional-dependencies"]
        server_dependencies = optional_dependencies["server"]
        dev_dependencies = optional_dependencies["dev"]

        self.assertIn("fastapi", server_dependencies)
        self.assertIn("uvicorn", server_dependencies)
        self.assertIn("httpx2", dev_dependencies)
        for dependency in server_dependencies:
            self.assertIn(dependency, dev_dependencies)

    def test_ruff_targets_python_314_with_project_line_lengths(self) -> None:
        pyproject = self.load_pyproject()

        ruff = pyproject["tool"]["ruff"]
        lint = ruff["lint"]
        pycodestyle = lint["pycodestyle"]

        self.assertEqual(ruff["line-length"], 100)
        self.assertEqual(ruff["target-version"], "py314")
        self.assertEqual(pycodestyle["max-line-length"], 120)

    def test_ruff_uses_project_lint_and_format_conventions(self) -> None:
        pyproject = self.load_pyproject()

        ruff = pyproject["tool"]["ruff"]
        lint = ruff["lint"]
        formatter = ruff["format"]

        self.assertEqual(lint["select"], ["E", "F", "I", "B", "UP", "SIM"])
        self.assertEqual(lint["ignore"], ["E111", "E114", "E117"])
        self.assertEqual(formatter["quote-style"], "double")
        self.assertEqual(formatter["indent-style"], "space")
        self.assertEqual(formatter["line-ending"], "auto")
        self.assertTrue(formatter["docstring-code-format"])

    def test_python_version_file_selects_latest_patch_series(self) -> None:
        python_version = (PROJECT_ROOT / ".python-version").read_text(encoding="utf-8").strip()

        self.assertEqual(python_version, "3.14.5")

    def test_migration_adr_matches_current_trigger_based_baseline(self) -> None:
        adr = (PROJECT_ROOT / "docs/adr/ADR-001-sqlite-migrations.md").read_text(encoding="utf-8")

        self.assertNotIn("trigger-heavy SQL scripts", adr)

    def test_plugin_activation_policy_documents_inert_migration_file_checks(self) -> None:
        blueprint = (PROJECT_ROOT / "BRANESPACE_PROJECT_BLUEPRINT.md").read_text(encoding="utf-8")
        adr = (PROJECT_ROOT / "docs/adr/ADR-008-durable-plugin-lifecycle-registry.md").read_text(
            encoding="utf-8"
        )

        for document in (blueprint, adr):
            normalized_document = " ".join(document.split())
            self.assertIn("migration file presence", normalized_document)
            self.assertIn("read migration contents", normalized_document)

    def test_plugin_activation_adr_rejects_phase_status_table_and_runtime_loading(
        self,
    ) -> None:
        adr = (
            PROJECT_ROOT / "docs/adr/ADR-012-plugin-activation-is-separate-from-runtime-loading.md"
        ).read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertIn("must not add a physical `plugin_phase_status` table", normalized_adr)
        self.assertIn("must not execute against the branespace kernel database", normalized_adr)
        self.assertIn("must not be populated during source discovery", normalized_adr)

    def test_plugin_owned_migration_adr_preserves_activation_and_storage_boundaries(
        self,
    ) -> None:
        adr = (
            PROJECT_ROOT
            / "docs/adr/ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md"
        ).read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertIn(
            "The user-facing activation command may orchestrate a plugin-owned migration phase",
            normalized_adr,
        )
        self.assertIn("Plugin-owned SQLite storage is optional", normalized_adr)
        self.assertIn("must never execute against the branespace kernel database", normalized_adr)
        self.assertIn(
            "Shared application data must not be modeled through common plugin DDL",
            normalized_adr,
        )


if __name__ == "__main__":
    unittest.main()
