from __future__ import annotations

import hashlib
import json
import posixpath
import re
import tomllib
import unittest
from datetime import date

from tests.support.architecture.adr_corpus import (
    ADR_ALLOWED_STATUSES,
    ADR_DIRECTORY,
    ADR_REFERENCE_PATTERN,
    ADR_TITLE_PATTERN,
    EXPECTED_PRE_CONSOLIDATION_ADR_IDS,
    GATE1_CONSOLIDATED_ADR_NUMBERS,
    GATE1_FORMER_ADR_IDS_BY_OWNER,
    adr_records,
    adr_status,
    markdown_section,
    proposed_decision_numbers,
    spine_former_id_rows,
)
from tools.core_release.release import (
    CORE_VERSION,
    DEV_REQUIREMENTS,
    SERVER_REQUIREMENTS,
)
from tools.release_support.inputs import validate_project_metadata
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class ProjectMetadataTests(unittest.TestCase):
    def load_pyproject(self) -> dict[str, object]:
        return tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_project_requires_python_314(self) -> None:
        pyproject = self.load_pyproject()
        project = pyproject["project"]
        setuptools = pyproject["tool"]["setuptools"]

        self.assertEqual(project["requires-python"], ">=3.14,<3.15")
        self.assertEqual(project["dynamic"], ["version"])
        self.assertNotIn("version", project)
        self.assertEqual(
            setuptools["dynamic"]["version"],
            {"attr": "branespace.release_identity.__version__"},
        )
        self.assertEqual(CORE_VERSION, "0.1.0")
        validate_project_metadata()

    def test_project_license_metadata_and_exact_legal_files(self) -> None:
        pyproject = self.load_pyproject()
        project = pyproject["project"]

        self.assertEqual(project["license"], "AGPL-3.0-only")
        self.assertEqual(
            project["license-files"],
            ["LICENSE", "docs/legal/COPYRIGHT", "LICENSING.md", "docs/legal/NOTICE"],
        )
        expected = {
            "LICENSE": "57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6",
            "docs/legal/COPYRIGHT": "c1e3e4911dd6d7218257bb156f9f54d7b0ad80103217eb83144d002a797cd579",
            "LICENSING.md": "b44d754120b72103cbc92d7c1e8a8b413ea58f605ff065e981bcdd968c5bfde6",
            "docs/legal/NOTICE": "666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91",
            "LICENSES/AGPL-3.0-only.txt": (
                "57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6"
            ),
            "LICENSES/Apache-2.0.txt": (
                "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
            ),
        }
        for relative, expected_digest in expected.items():
            with self.subTest(relative=relative):
                contents = (PROJECT_ROOT / relative).read_bytes()
                self.assertEqual(hashlib.sha256(contents).hexdigest(), expected_digest)

        shell_package = json.loads((PROJECT_ROOT / "shell/web/package.json").read_bytes())
        shell_lock = json.loads((PROJECT_ROOT / "shell/web/package-lock.json").read_bytes())
        self.assertTrue(shell_package["private"])
        self.assertEqual(shell_package["license"], "AGPL-3.0-only")
        self.assertEqual(shell_lock["packages"][""]["license"], "AGPL-3.0-only")

    def test_dev_dependencies_include_ruff(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        dev_dependencies = project["optional-dependencies"]["dev"]

        self.assertEqual(tuple(dev_dependencies), DEV_REQUIREMENTS)

    def test_http_server_dependencies_are_optional_and_testable_in_dev(self) -> None:
        pyproject = self.load_pyproject()

        project = pyproject["project"]
        optional_dependencies = project["optional-dependencies"]
        server_dependencies = optional_dependencies["server"]
        dev_dependencies = optional_dependencies["dev"]

        self.assertEqual(project["dependencies"], [])
        self.assertEqual(tuple(server_dependencies), SERVER_REQUIREMENTS)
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

    def test_adr_numbers_are_unique_and_match_titles(self) -> None:
        records = adr_records()
        numbers = [number for number, _, _ in records]

        self.assertFalse((ADR_DIRECTORY / "LEGACY-MAP.md").exists())
        self.assertFalse((ADR_DIRECTORY / "companions").exists())
        self.assertEqual(len(numbers), len(set(numbers)))
        self.assertTrue(GATE1_CONSOLIDATED_ADR_NUMBERS.issubset(set(numbers)))
        for extra in set(numbers) - GATE1_CONSOLIDATED_ADR_NUMBERS:
            self.assertGreaterEqual(int(extra), 21, extra)
        for number, path, contents in records:
            self.assertEqual(path.parents[1], ADR_DIRECTORY / "decisions", path)
            title_match = ADR_TITLE_PATTERN.search(contents)
            self.assertIsNotNone(title_match, path)
            self.assertEqual(title_match.group("number"), number, path)

    def test_adrs_have_valid_dates_core_sections_and_statuses(self) -> None:
        for _, path, contents in adr_records():
            date_lines = re.findall(r"^Date: (\d{4}-\d{2}-\d{2})$", contents, re.MULTILINE)

            self.assertEqual(len(date_lines), 1, path)
            date.fromisoformat(date_lines[0])
            for heading in ("Status", "Context", "Decision", "Consequences"):
                self.assertEqual(contents.count(f"## {heading}\n"), 1, path)
            status = adr_status(contents)
            self.assertIn(status, ADR_ALLOWED_STATUSES, path)
            self.assertNotIn("Normative companion:", contents, path)
            self.assertNotIn("\nAmends:", contents, path)
            if status == "Accepted":
                self.assertNotIn("[Proposal]", contents, path)
            self.assertLessEqual(len(contents.splitlines()), 400, path)

    def test_adr_references_resolve(self) -> None:
        records = adr_records()
        known_numbers = {number for number, _, _ in records}
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        documents = [contents for _, _, contents in records]
        documents.append(register)

        referenced_numbers = {
            match.group("number")
            for contents in documents
            for match in ADR_REFERENCE_PATTERN.finditer(contents)
        }

        self.assertEqual(referenced_numbers - known_numbers, set())
        for _label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", register):
            if re.match(r"^[a-zA-Z][\w+.-]*:", target) or target.startswith("#"):
                continue
            relative = posixpath.normpath(posixpath.join("docs/adr", target.split("#", 1)[0]))
            self.assertTrue((PROJECT_ROOT / relative).is_file(), relative)

    def test_current_decision_spine_contains_only_accepted_adrs(self) -> None:
        records = adr_records()
        statuses = {number: adr_status(contents) for number, _, contents in records}
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine_anchors = [anchor for anchor, _ in spine_former_id_rows(register)]

        self.assertEqual(len(spine_anchors), len(set(spine_anchors)))
        self.assertEqual(
            {
                number: statuses.get(number)
                for number in spine_anchors
                if statuses.get(number) != "Accepted"
            },
            {},
        )

    def test_current_decision_spine_is_the_complete_accepted_corpus(self) -> None:
        records = adr_records()
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine_numbers = {anchor for anchor, _ in spine_former_id_rows(register)}
        accepted_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Accepted"
        }

        self.assertEqual(spine_numbers, accepted_numbers)

    def test_proposed_decision_register_matches_proposed_adrs(self) -> None:
        records = adr_records()
        proposed_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Proposed"
        }
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        registered = proposed_decision_numbers(register)

        self.assertEqual(len(registered), len(set(registered)))
        self.assertEqual(set(registered), proposed_numbers)

    def test_accepted_status_metadata_does_not_reference_proposed_adrs(self) -> None:
        records = adr_records()
        statuses = {number: adr_status(contents) for number, _, contents in records}

        for _, path, contents in records:
            if adr_status(contents) != "Accepted":
                continue
            status_section = markdown_section(contents, "Status")
            proposed_references = {
                number
                for number in ADR_REFERENCE_PATTERN.findall(status_section)
                if statuses.get(number) == "Proposed"
            }

            self.assertEqual(proposed_references, set(), path)

    def test_former_adr_ids_form_a_complete_disjoint_partition(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        rows = spine_former_id_rows(register)
        anchors = [anchor for anchor, _ in rows]

        self.assertEqual(anchors, sorted(set(anchors)))
        seen: list[str] = []
        for anchor, former_ids in rows:
            if anchor in GATE1_CONSOLIDATED_ADR_NUMBERS:
                self.assertLessEqual(
                    set(GATE1_FORMER_ADR_IDS_BY_OWNER[anchor]),
                    set(former_ids),
                    f"Active ADR-{anchor} must retain its original former IDs",
                )
            seen.extend(former_ids)
        self.assertEqual(len(seen), len(set(seen)), "Duplicate former ADR ID in spine")
        self.assertEqual(set(seen), EXPECTED_PRE_CONSOLIDATION_ADR_IDS)


class AcceptedBrowserShellBindingAdrTests(unittest.TestCase):
    def test_development_entry_uses_durable_binding_without_implicit_pairing(self) -> None:
        start = (PROJECT_ROOT / "shell/web/src/bootstrap/startShell.tsx").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("development_reattachment_v1", start)
        proxy = (PROJECT_ROOT / "shell/web/vite.config.ts").read_text(encoding="utf-8")
        self.assertIn("server.middlewares.use(validateDevelopmentShellProxy)", proxy)


if __name__ == "__main__":
    unittest.main()
