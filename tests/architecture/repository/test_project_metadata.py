from __future__ import annotations

import re
import tomllib
import unittest
from datetime import date
from pathlib import Path

from tests.support.architecture.adr_corpus import (
    ADR_ALLOWED_STATUSES,
    ADR_AMENDMENT_DECLARATION_PATTERN,
    ADR_BASELINE_COMMIT,
    ADR_BASELINE_TAG,
    ADR_COMPANION_DECLARATION_PATTERN,
    ADR_COMPANION_DIRECTORY,
    ADR_DIRECTORY,
    ADR_LEGACY_MAP,
    ADR_REFERENCE_PATTERN,
    ADR_TITLE_PATTERN,
    COMPANION_CLAIM_PATTERN,
    COMPANION_STATUS_PATTERN,
    CURRENT_ADR_NUMBERS,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    git_output,
    legacy_records,
    markdown_section,
)
from tools.release import (
    CORE_VERSION,
    DEV_REQUIREMENTS,
    SERVER_REQUIREMENTS,
    validate_release_inputs,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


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
        self.assertEqual(CORE_VERSION, "0.1.0rc1")
        validate_release_inputs(check_host=False, check_git=False)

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

    def test_migration_adr_matches_current_trigger_based_baseline(self) -> None:
        adr = (PROJECT_ROOT / "docs/adr/ADR-001-sqlite-migrations.md").read_text(encoding="utf-8")

        self.assertNotIn("trigger-heavy SQL scripts", adr)

    def test_plugin_activation_policy_documents_inert_migration_file_checks(self) -> None:
        adr = (PROJECT_ROOT / "docs/adr/ADR-008-durable-plugin-lifecycle-registry.md").read_text(
            encoding="utf-8"
        )

        normalized_adr = " ".join(adr.split())
        self.assertIn("migration file presence", normalized_adr)
        self.assertIn("read migration contents", normalized_adr)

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
        self.assertIn("memory.provider_database.transaction.v1", normalized_adr)
        self.assertIn(
            "authoritative only inside the exact selected plugin's typed",
            normalized_adr,
        )
        self.assertIn("must not share truth through common DDL", normalized_adr)

    def test_adr_numbers_are_unique_and_match_titles(self) -> None:
        records = adr_records()
        numbers = [number for number, _, _ in records]

        self.assertEqual(len(numbers), len(set(numbers)))
        for number, path, contents in records:
            title_match = ADR_TITLE_PATTERN.search(contents)

            self.assertIsNotNone(title_match, path)
            self.assertEqual(title_match.group("number"), number, path)

    def test_current_and_legacy_adr_identities_are_complete_and_reserved(self) -> None:
        current_numbers = {number for number, _, _ in adr_records()}
        legacy = legacy_records()
        legacy_numbers = [number for number, _, _, _ in legacy]
        expected_reserved_numbers = {f"{number:03}" for number in range(1, 128)}
        legacy_map = ADR_LEGACY_MAP.read_text(encoding="utf-8")

        self.assertEqual(current_numbers, CURRENT_ADR_NUMBERS)
        self.assertEqual(len(legacy_numbers), 87)
        self.assertEqual(len(legacy_numbers), len(set(legacy_numbers)))
        self.assertEqual(current_numbers & set(legacy_numbers), set())
        self.assertEqual(current_numbers | set(legacy_numbers), expected_reserved_numbers)
        self.assertIn(ADR_BASELINE_TAG, legacy_map)
        self.assertIn(ADR_BASELINE_COMMIT, legacy_map)
        self.assertIn("The next eligible\nnumber is `128`", legacy_map)

        for number, title, disposition, anchors in legacy:
            self.assertTrue(title.strip(), number)
            anchor_numbers = set(ADR_REFERENCE_PATTERN.findall(anchors))
            if disposition == "Rejected":
                self.assertEqual(anchors, "None", number)
            else:
                self.assertGreater(len(anchor_numbers), 0, number)
                self.assertEqual(anchor_numbers - current_numbers, set(), number)

    def test_legacy_baseline_tag_is_annotated_and_matches_map(self) -> None:
        self.assertTrue((PROJECT_ROOT / ".git").exists())
        self.assertEqual(git_output("cat-file", "-t", ADR_BASELINE_TAG).strip(), "tag")
        self.assertEqual(
            git_output("rev-parse", f"{ADR_BASELINE_TAG}^{{}}").strip(),
            ADR_BASELINE_COMMIT,
        )

        title_output = git_output("grep", "-h", "^# ADR-", ADR_BASELINE_TAG, "--", "docs/adr")
        title_matches = list(ADR_TITLE_PATTERN.finditer(title_output))
        baseline_titles = {
            match.group("number"): match.group().split(": ", 1)[1] for match in title_matches
        }
        expected_numbers = {f"{number:03}" for number in range(1, 120)}

        self.assertEqual(len(title_matches), 119)
        self.assertEqual(set(baseline_titles), expected_numbers)
        for number, title, _, _ in legacy_records():
            self.assertEqual(title, baseline_titles[number], number)

    def test_adrs_have_valid_dates_core_sections_and_statuses(self) -> None:
        for _, path, contents in adr_records():
            date_lines = re.findall(r"^Date: (\d{4}-\d{2}-\d{2})$", contents, re.MULTILINE)

            self.assertEqual(len(date_lines), 1, path)
            date.fromisoformat(date_lines[0])
            for heading in ("Status", "Context", "Decision"):
                self.assertEqual(contents.count(f"## {heading}\n"), 1, path)
            self.assertIn(adr_status(contents), ADR_ALLOWED_STATUSES, path)

    def test_adr_references_resolve(self) -> None:
        records = adr_records()
        known_numbers = {number for number, _, _ in records}
        documents = [contents for _, _, contents in records]
        documents.append((ADR_DIRECTORY / "README.md").read_text(encoding="utf-8"))

        referenced_numbers = {
            match.group("number")
            for contents in documents
            for match in ADR_REFERENCE_PATTERN.finditer(contents)
        }

        self.assertEqual(referenced_numbers - known_numbers, set())

    def test_current_decision_spine_contains_only_accepted_adrs(self) -> None:
        records = adr_records()
        statuses = {number: adr_status(contents) for number, _, contents in records}
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        spine_numbers = {match.group("number") for match in ADR_REFERENCE_PATTERN.finditer(spine)}

        self.assertGreater(len(spine_numbers), 0)
        self.assertEqual(
            {
                number: statuses[number]
                for number in spine_numbers
                if statuses[number] != "Accepted"
            },
            {},
        )

    def test_current_decision_spine_is_the_complete_accepted_corpus(self) -> None:
        records = adr_records()
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")
        spine_numbers = set(ADR_REFERENCE_PATTERN.findall(spine))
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
        proposals = markdown_section(register, "Proposed Decisions")
        registered_numbers = set(re.findall(r"^- ADR-(\d{3}):", proposals, re.MULTILINE))

        self.assertEqual(registered_numbers, proposed_numbers)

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

    def test_cross_adr_amendments_have_reciprocal_metadata(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}
        paths_by_number = {number: path for number, path, _ in records}
        declared_targets = {
            number: adr_declared_amendment_targets(contents) for number, _, contents in records
        }

        for source, path, contents in records:
            status_section = markdown_section(contents, "Status")
            declarations = list(ADR_AMENDMENT_DECLARATION_PATTERN.finditer(status_section))
            self.assertLessEqual(len(declarations), 1, path)
            amenders = set(re.findall(r"^Amended by ADR-(\d{3})\b", status_section, re.MULTILINE))
            for amender in amenders:
                self.assertIn(amender, declared_targets, path)
                self.assertIn(source, declared_targets.get(amender, set()), path)

        for amender, targets in declared_targets.items():
            for target in targets:
                self.assertIn(target, contents_by_number, paths_by_number[amender])
                target_status = markdown_section(contents_by_number.get(target, ""), "Status")
                self.assertRegex(
                    target_status,
                    rf"(?m)^Amended by ADR-{amender}\b",
                    paths_by_number[target],
                )

    def test_normative_companions_are_exact_single_layer_and_status_bound(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}
        paths_by_number = {number: path for number, path, _ in records}
        claims: dict[str, tuple[str, str]] = {}

        for number, path, contents in records:
            status_section = markdown_section(contents, "Status")
            declarations = list(ADR_COMPANION_DECLARATION_PATTERN.finditer(status_section))

            self.assertLessEqual(len(declarations), 1, path)
            if not declarations:
                continue
            relative_path = declarations[0].group("path")
            self.assertNotIn("..", Path(relative_path).parts, path)
            self.assertNotIn(number, claims, path)
            status = adr_status(contents)
            self.assertEqual(status, "Accepted", path)
            claims[number] = (relative_path, status)

        companions: dict[str, tuple[str, str, Path, str]] = {}
        companion_paths = tuple(sorted(ADR_COMPANION_DIRECTORY.iterdir()))
        for path in companion_paths:
            self.assertFalse(path.is_symlink(), path)
            self.assertTrue(path.is_file(), path)
            self.assertEqual(path.suffix, ".md", path)
            contents = path.read_text(encoding="utf-8")
            matches = list(COMPANION_STATUS_PATTERN.finditer(contents))
            claim_matches = list(COMPANION_CLAIM_PATTERN.finditer(contents))
            self.assertEqual(len(matches), 1, path)
            self.assertEqual(len(claim_matches), 1, path)
            self.assertEqual(claim_matches[0].group("number"), matches[0].group("number"), path)
            relative_path = path.relative_to(PROJECT_ROOT).as_posix()
            self.assertNotIn(relative_path, companions, path)
            match = matches[0]
            companions[relative_path] = (
                match.group("number"),
                match.group("status"),
                path,
                contents,
            )

        self.assertGreater(len(claims), 0)
        self.assertEqual(
            {relative_path for relative_path, _ in claims.values()},
            set(companions),
        )

        for owner, (relative_path, status) in claims.items():
            companion_owner, companion_status, path, contents = companions[relative_path]
            self.assertIn(owner, contents_by_number, path)
            self.assertEqual(companion_owner, owner, path)
            self.assertEqual(companion_status, status, path)
            for other_path in companions:
                if other_path != relative_path:
                    self.assertNotIn(other_path, contents, path)

        self.assertEqual(set(claims), {owner for owner, _, _, _ in companions.values()})
        for owner in claims:
            self.assertIn(owner, paths_by_number)

    def test_superseded_adrs_have_reciprocal_metadata(self) -> None:
        records = adr_records()
        contents_by_number = {number: contents for number, _, contents in records}

        for number, path, contents in records:
            if adr_status(contents) != "Superseded":
                continue
            targets = re.findall(r"\bSuperseded by ADR-(\d{3})\b", contents)

            self.assertEqual(len(targets), 1, path)
            target = targets[0]
            self.assertNotEqual(target, number, path)
            self.assertIn(target, contents_by_number, path)
            self.assertIn(f"Supersedes ADR-{number}", contents_by_number[target])


if __name__ == "__main__":
    unittest.main()
