from __future__ import annotations

import re
import tomllib
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADR_DIRECTORY = PROJECT_ROOT / "docs" / "adr"
SUPPORTING_DIRECTORY = PROJECT_ROOT / "docs" / "superpowers"
ADR_FILENAME_PATTERN = re.compile(r"ADR-(?P<number>\d{3})-.+\.md\Z")
ADR_TITLE_PATTERN = re.compile(r"\A# ADR-(?P<number>\d{3}): .+$", re.MULTILINE)
ADR_REFERENCE_PATTERN = re.compile(r"\bADR-(?P<number>\d{3})\b")
ADR_AMENDMENT_DECLARATION_PATTERN = re.compile(
    r"^Amends: (?P<targets>ADR-\d{3}(?:, ADR-\d{3})*)$",
    re.MULTILINE,
)
ADR_COMPANION_DECLARATION_PATTERN = re.compile(
    r"^Normative companion: "
    r"(?P<path>docs/superpowers/(?:specs|plans)/[a-z0-9][a-z0-9._/-]*\.md)$",
    re.MULTILINE,
)
COMPANION_STATUS_PATTERN = re.compile(
    r"^Status: (?P<status>Proposed|Accepted|Superseded|Rejected) "
    r"normative companion to ADR-(?P<number>\d{3})$",
    re.MULTILINE,
)
ADR_ALLOWED_STATUSES = frozenset(("Proposed", "Accepted", "Superseded", "Rejected"))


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

    def test_adr_numbers_are_unique_and_match_titles(self) -> None:
        records = adr_records()
        numbers = [number for number, _, _ in records]

        self.assertEqual(len(numbers), len(set(numbers)))
        for number, path, contents in records:
            title_match = ADR_TITLE_PATTERN.search(contents)

            self.assertIsNotNone(title_match, path)
            self.assertEqual(title_match.group("number"), number, path)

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

    def test_current_decision_spine_excludes_historical_evidence(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")
        historical = markdown_section(register, "Historical Rollout And Evidence Index")
        spine_numbers = set(ADR_REFERENCE_PATTERN.findall(spine))
        historical_numbers = set(ADR_REFERENCE_PATTERN.findall(historical))

        self.assertGreater(len(historical_numbers), 0)
        self.assertEqual(spine_numbers & historical_numbers, set())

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
            claims[number] = (relative_path, adr_status(contents))

        companions: dict[str, tuple[str, str, Path, str]] = {}
        for path in sorted(SUPPORTING_DIRECTORY.rglob("*.md")):
            contents = path.read_text(encoding="utf-8")
            matches = list(COMPANION_STATUS_PATTERN.finditer(contents))
            if not matches:
                continue

            self.assertEqual(len(matches), 1, path)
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


def adr_records() -> tuple[tuple[str, Path, str], ...]:
    records: list[tuple[str, Path, str]] = []
    for path in sorted(ADR_DIRECTORY.glob("ADR-*.md")):
        filename_match = ADR_FILENAME_PATTERN.fullmatch(path.name)
        if filename_match is None:
            raise AssertionError(f"ADR filename is invalid: {path}")
        records.append(
            (
                filename_match.group("number"),
                path,
                path.read_text(encoding="utf-8"),
            )
        )
    return tuple(records)


def adr_status(contents: str) -> str:
    status_section = markdown_section(contents, "Status")
    for line in status_section.splitlines():
        if line.strip():
            return line.strip()
    raise AssertionError("ADR Status section is empty.")


def adr_declared_amendment_targets(contents: str) -> set[str]:
    status_section = markdown_section(contents, "Status")
    return {
        reference.group("number")
        for clause in ADR_AMENDMENT_DECLARATION_PATTERN.finditer(status_section)
        for reference in ADR_REFERENCE_PATTERN.finditer(clause.group("targets"))
    }


def markdown_section(contents: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if contents.count(marker) != 1:
        raise AssertionError(f"Markdown section must occur exactly once: {heading}")
    section = contents.split(marker, 1)[1]
    return section.split("\n## ", 1)[0]


if __name__ == "__main__":
    unittest.main()
