from __future__ import annotations

import hashlib
import json
import re
import tomllib
import unittest
from datetime import date
from pathlib import Path

from branespace.app.services.plugin_runtime.onboarding_expansion import (
    ONBOARDING_RUNTIME_PLUGIN_IDS,
)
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

BROWSER_BINDING_ADR_FILE = (
    ADR_DIRECTORY
    / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
)
BROWSER_BINDING_COMPANION_FILE = (
    ADR_COMPANION_DIRECTORY / "2026-09-05-local-shell-browser-binding-v2-contract.md"
)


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

    def test_project_license_metadata_and_exact_legal_files(self) -> None:
        pyproject = self.load_pyproject()
        project = pyproject["project"]

        self.assertEqual(project["license"], "AGPL-3.0-only")
        self.assertEqual(
            project["license-files"],
            ["LICENSE", "COPYRIGHT", "LICENSING.md", "NOTICE"],
        )
        expected = {
            "LICENSE": "57c8ff33c9c0cfc3ef00e650a1cc910d7ee479a8bc509f6c9209a7c2a11399d6",
            "COPYRIGHT": "c1e3e4911dd6d7218257bb156f9f54d7b0ad80103217eb83144d002a797cd579",
            "LICENSING.md": "b44d754120b72103cbc92d7c1e8a8b413ea58f605ff065e981bcdd968c5bfde6",
            "NOTICE": "666ae43416381478c1aff5835178eb6bce932b82c66285886a669add436afc91",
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
        expected_reserved_numbers = {f"{number:03}" for number in range(1, 163)}
        legacy_map = ADR_LEGACY_MAP.read_text(encoding="utf-8")

        self.assertEqual(current_numbers, CURRENT_ADR_NUMBERS)
        self.assertEqual(len(legacy_numbers), 87)
        self.assertEqual(len(legacy_numbers), len(set(legacy_numbers)))
        self.assertEqual(current_numbers & set(legacy_numbers), set())
        self.assertEqual(current_numbers | set(legacy_numbers), expected_reserved_numbers)
        self.assertIn(ADR_BASELINE_TAG, legacy_map)
        self.assertIn(ADR_BASELINE_COMMIT, legacy_map)
        self.assertIn("The next eligible\nnumber is `163`", legacy_map)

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

        adr_138 = contents_by_number["138"]
        normalized_138 = " ".join(adr_138.split())
        self.assertEqual(adr_status(adr_138), "Accepted")
        self.assertEqual(
            declared_targets["138"],
            {"040", "079", "116", "134", "136"},
        )
        self.assertLessEqual(len(adr_138.splitlines()), 305)
        for required in (
            "agent.run.single_move.conversation_history.model_only.v1",
            "agent.run.single_move.conversation_history.contextual.v1",
            "context.read_bounded_conversation_history()",
            "agent.run.conversation_context_egress_authority_scope.v2",
            "existing `model.infer.authority_scope.v1` grant and this "
            "context-egress grant are conjunctive",
            "Neither can substitute for the other",
            "before any history materialization or handle issuance",
            "immediately before accepting the bound model callback",
            "atomically activates both exact records",
            "history-profile revoke revokes only the history grant",
            "already hard-bounded and materialized immutable snapshot",
            "full issued ordered handle tuple exactly once",
            "Zero prior context is valid",
            "newest whole pairs that fit all limits",
            "kernel.conversation.turn.context_selected",
            "all-or-none ADR-105 input-lineage batch",
            "Core does not discover ambient prior material",
        ):
            self.assertIn(required, normalized_138)
        for forbidden in (
            "conversation.context.compose",
            "agent.run.composition_preset.conversation_context.v1",
            "agent.run.single_move.conversation_history.v1",
            "agent.run.single_move.conversation_history_contextual.v1",
        ):
            self.assertNotIn(forbidden, normalized_138)

        for reciprocal_number in ("040", "079", "116"):
            reciprocal = " ".join(contents_by_number[reciprocal_number].split())
            self.assertIn(
                "agent.run.conversation_history_egress_authority_scope.v1",
                reciprocal,
                paths_by_number[reciprocal_number],
            )
        for reciprocal_number in ("134", "136"):
            reciprocal = " ".join(contents_by_number[reciprocal_number].split())
            self.assertIn(
                "agent.run.conversation_context_egress_authority_scope.v2",
                reciprocal,
                paths_by_number[reciprocal_number],
            )

        adr_004 = contents_by_number["004"]
        adr_136 = contents_by_number["136"]
        normalized_004 = " ".join(adr_004.split())
        normalized_136 = " ".join(adr_136.split())
        self.assertEqual(
            declared_targets["136"],
            {"004", "071", "079", "081", "116", "132", "134"},
        )
        self.assertIn("Amended by ADR-136 on 2026-08-23", adr_004)
        self.assertIn("facade alignment recorded on 2026-08-25", normalized_004)
        self.assertIn(
            "branespace.plugin_api.contracts.models.infer_contextual_v1",
            normalized_004,
        )
        self.assertIn("Facade alignment recorded on 2026-08-25", adr_136)
        for required in (
            "no artifact access or materialization",
            "Import availability alone proves neither provider compatibility nor authority, "
            "disclosure admission, native encoding correctness, or successful materialization",
        ):
            self.assertIn(required, normalized_004)
        self.assertIn(
            "grants no artifact access, materialization, egress authority, routing, "
            "compatibility, or native encoding correctness",
            normalized_136,
        )

    def test_accepted_spatial_semantic_neighborhood_adr_is_closed_and_bounded(self) -> None:
        path = (
            ADR_DIRECTORY
            / "ADR-140-plugin-owned-cross-session-semantic-neighborhood-and-spatial-projection-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        status = markdown_section(adr, "Status")
        normalized = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), {"088", "133", "134"})
        self.assertNotIn("Normative companion:", status)
        self.assertLessEqual(len(adr.splitlines()), 400)
        for required in (
            "ai.branespace.core.spatial_semantics",
            "ai.branespace.spatial.local_lexical",
            "ai.branespace.spatial.local_lexical.default",
            "spatial.semantic_neighborhood.rank",
            "spatial.semantic_neighborhood.rank.request.v1",
            "spatial.semantic_neighborhood.rank.response.v1",
            "both requires and provides the exact capability",
            "no-network, no-external-effect lexical ranking proof at `low` risk",
            "optional canonical string `focus_turn_id`",
            "the field is never present as null",
            "integer `score_micros`",
            "`score_micros` is not an integer in `[0, 1_000_000]`",
            "score = score_micros / 1_000_000",
            "newest at most eight completed turns",
            "at most sixteen messages and 64 KiB",
            "newest sixty-four non-archived sessions other than the active session",
            "at most four newest completed turns per session",
            "at most 128 candidate turns",
            "at most 256 messages, and 512 KiB",
            "Each individual item is capped at 32 KiB",
            "between one and twenty-four neighbors",
            "descending score_micros ascending target session id ascending target message id "
            "ascending source message id",
            "never merges sessions",
            "supplies model context",
            "The initial provider is stateless",
            "Decorative atmosphere must not masquerade as semantic objects",
            "must not fabricate particles when Core returned no neighbors",
            "ADR-133's closed onboarding expansion",
            "no other spatial provider or generic runtime operation inherits eligibility",
            "an `assistant` node may select only that generated message's ordered output artifacts",
            "a cross-session `user` node receives no thumbnail",
            "at most six content-free artifact descriptors",
            "contains no bytes, artifact id, content-object id",
            "deduplicate by immutable version identity",
            "complete session projection proves that immutable version's first turn appearance",
            "image-only candidate discovery are not eligible",
            "provider response, ranking input, validated semantic projection, and public node schema "
            "remain text-and-identity only",
            "AVIF, BMP, GIF, JPEG, PNG, and WebP",
            "Per message node the first at most six eligible artifacts",
            "at most twenty-four media items and 48 MiB of exact encoded content",
            "no more than four content reads concurrently",
            "no more than two image decodes concurrently",
            "intrinsic edge exceeds 8192 pixels",
            "total intrinsic area exceeds 33,554,432 pixels",
            "at most 512 by 512 pixels",
            "its `source_watermark`, current freshness",
            "Any mismatch suppresses the result",
            "Stale cards are noninteractive",
            "Browser object URLs are ephemeral",
            "revoked on replacement, projection invalidation, view disposal, or eviction",
            "may not enter particle DOM metadata, URLs, logs, telemetry, or model/provider egress",
        ):
            self.assertIn(required, normalized, path)

        for forbidden in (
            "Core-owned vector index",
            "Shell-owned semantic truth",
            "persistent similarity relation",
            "Memory-private rows are spatial candidates",
            "required `focus_turn_id`",
            "`focus_turn_id`: null",
        ):
            self.assertNotIn(forbidden, normalized, path)

        adr_133_path = ADR_DIRECTORY / "ADR-133-bounded-onboarding-runtime-generation-expansion.md"
        adr_133 = adr_133_path.read_text(encoding="utf-8")
        self.assertIn("Amended by ADR-140 on 2026-08-26", adr_133)
        closed_runtime_match = re.search(
            r"The operation may add only these first-party onboarding runtimes:\n\n"
            r"```text\n(?P<plugin_ids>.*?)\n```",
            adr_133,
            re.DOTALL,
        )
        self.assertIsNotNone(closed_runtime_match, adr_133_path)
        if closed_runtime_match is None:
            self.fail(adr_133_path)
        expected_registration_only_plugin_ids = frozenset(
            {
                "ai.branespace.core.agentic_engine",
                "ai.branespace.provider.openai",
                "ai.branespace.provider.ollama",
                "ai.branespace.spatial.local_lexical",
            }
        )
        self.assertEqual(
            frozenset(closed_runtime_match.group("plugin_ids").splitlines()),
            expected_registration_only_plugin_ids,
        )
        self.assertEqual(
            ONBOARDING_RUNTIME_PLUGIN_IDS,
            expected_registration_only_plugin_ids
            | {
                "ai.branespace.memory.local_vector",
                "ai.branespace.provider.computer.local_macos",
            },
        )
        normalized_133 = " ".join(adr_133.split())
        for required in (
            "exact **delta boundary**",
            "candidate loaded-plugin set minus the current loaded-plugin set",
            "exact requested onboarding runtimes",
            "normalized non-callable contribution projection",
            "complete loaded-plugin set remains a subset of the closed onboarding set",
            "failure reported for an unrequested, non-loaded plugin",
            "Before any runtime entrypoint import",
            "exact union of current loaded-plugin IDs and requested onboarding IDs",
            "cannot execute an activated outside-set entrypoint",
        ):
            self.assertIn(required, normalized_133, adr_133_path)

        adr_146_path = ADR_DIRECTORY / "ADR-146-standard-agentic-foundation-onboarding-boundary.md"
        normalized_146 = " ".join(adr_146_path.read_text(encoding="utf-8").split())
        for required in (
            "closed foundation-addition set",
            "unrelated registration-only runtimes already mounted by Core may coexist",
            "exact local Memory resolvers may already be present",
            "settings snapshot matches the exact activated Memory plugin version and manifest digest",
            "exact unchanged selector values",
        ):
            self.assertIn(required, normalized_146, adr_146_path)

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


class AcceptedBrowserShellBindingAdrTests(unittest.TestCase):
    @staticmethod
    def normalized(path: Path = BROWSER_BINDING_ADR_FILE) -> str:
        return " ".join(path.read_text(encoding="utf-8").split())

    def test_browser_binding_adr_is_accepted_bounded_and_reciprocal(self) -> None:
        adr = BROWSER_BINDING_ADR_FILE.read_text(encoding="utf-8")
        records = {number: contents for number, _, contents in adr_records()}

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), {"040", "042", "126"})
        self.assertLessEqual(len(adr.splitlines()), 300)
        self.assertIn(
            "Normative companion: "
            "docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md",
            markdown_section(adr, "Status"),
        )
        for target in ("040", "042", "126"):
            with self.subTest(target=target):
                self.assertIn(
                    "Amended by ADR-162 on 2026-09-05",
                    markdown_section(records[target], "Status"),
                )

    def test_browser_binding_stable_origin_open_and_pair_are_explicit(self) -> None:
        decision = " ".join(
            markdown_section(BROWSER_BINDING_ADR_FILE.read_text(), "Decision").split()
        )

        for clause in (
            "One Branespace home owns one non-secret `installation_id`",
            "binds an actual listener to `127.0.0.1:0`",
            "Later launches bind exactly the persisted port",
            "shell.open ->",
            "mint no authority",
            "shell.pair ->",
            "per-home runtime lock",
            "keeps both listeners across bounded child restart",
        ):
            self.assertIn(clause, decision)

    def test_browser_binding_credential_renewal_and_revocation_are_closed(self) -> None:
        decision = " ".join(
            markdown_section(BROWSER_BINDING_ADR_FILE.read_text(), "Decision").split()
        )

        for clause in (
            "non-extractable ECDSA P-256 private `CryptoKey`",
            "stores only the matching canonical 91-byte SPKI public key",
            "require no old ADR-040 bearer",
            "current process-local shared ADR-040 bearer",
            "immutable `binding_id` and page-instance provenance",
            "Bearer possession alone never authorizes pairing",
            "Revocation targets one `binding_id`",
            "Cleanup failure after the durable revocation disables the coordinator",
        ):
            self.assertIn(clause, decision)

    def test_browser_binding_transient_loss_preserves_composition(self) -> None:
        decision = " ".join(
            markdown_section(BROWSER_BINDING_ADR_FILE.read_text(), "Decision").split()
        )

        self.assertIn(
            "Composition independently has `LOADING | OPEN | LOCKED | SUSPENDED`",
            decision,
        )
        self.assertIn("retains open views, locks command bridges", decision)
        self.assertIn("never invokes destructive view retirement", decision)
        self.assertIn("unmounts privileged ADR-153 iframe contexts", decision)

    def test_browser_binding_companion_fixes_protocol_crypto_and_projection(self) -> None:
        companion = self.normalized(BROWSER_BINDING_COMPANION_FILE)

        self.assertIn("Status: Accepted normative companion to ADR-162", companion)
        for clause in (
            "BRANESPACE-SHELL-BINDING-V2\\0",
            "exactly 64 bytes",
            "encode_dss_signature",
            "launch_presenter_mac",
            "POST /api/v2/shell/browser-bindings/registration-challenges",
            "POST /api/v2/shell/browser-bindings/{binding_id}/renewals",
            "bearer forbidden",
            "shell.browser_authority_generation.v2",
            "POST /api/v2/shell/browser-bindings/{binding_id}/pairings",
            "challenge_consumed",
            "local_shell_browser_bindings",
            "There is deliberately no origin or installation/origin uniqueness constraint",
            "no unconditional delete trigger",
        ):
            self.assertIn(clause, companion)

        self.assertNotIn("HMAC fallback", companion)
        self.assertNotIn("canonical JSON signing", companion)

    def test_browser_binding_register_numbering_and_security_are_current(self) -> None:
        register = self.normalized(ADR_DIRECTORY / "README.md")
        legacy = self.normalized(ADR_DIRECTORY / "LEGACY-MAP.md")
        security = self.normalized(PROJECT_ROOT / ".github" / "SECURITY.md")

        self.assertIn("ADR-153 -> ADR-154 -> ADR-162", register)
        self.assertIn("The next eligible number is `163`", register)
        self.assertIn("The next eligible number is `163`", legacy)
        self.assertIn("Later renewal needs no old bearer", security)
        self.assertIn("Ordinary open never mints authority", security)
        self.assertIn("does not authenticate an absent Core", security)


if __name__ == "__main__":
    unittest.main()
