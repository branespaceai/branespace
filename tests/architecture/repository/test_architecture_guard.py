from __future__ import annotations

import subprocess
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tools.repository.architecture_guard import (
    ArchitectureConfig,
    ArchitecturePolicyInputError,
    ExceptionEntry,
    evaluate_architecture,
    git_owned_paths,
    git_tracked_paths,
    inspect_python_packages,
    load_architecture_config,
    load_exception_ledger,
    render_exception_candidates,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

TODAY = date(2026, 7, 26)
CONFIG = ArchitectureConfig(
    source_line_warning=800,
    source_line_hard_limit=1000,
    package_direct_child_review=16,
    package_direct_child_hard_limit=32,
    exception_ledger="architecture-exceptions.toml",
    exception_max_days=180,
)


class ArchitectureGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)

    def write_source(self, path: str, line_count: int = 1) -> str:
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("line\n" * line_count, encoding="utf-8")
        return path

    def make_package(
        self,
        path: str,
        *,
        module_count: int = 0,
        child_package_count: int = 0,
        include_main: bool = False,
    ) -> tuple[str, ...]:
        paths = [self.write_source(f"{path}/__init__.py")]
        if include_main:
            paths.append(self.write_source(f"{path}/__main__.py"))
        for index in range(module_count):
            paths.append(self.write_source(f"{path}/module_{index:03}.py"))
        for index in range(child_package_count):
            paths.append(self.write_source(f"{path}/child_{index:03}/__init__.py"))
        return tuple(paths)

    def exception(
        self,
        rule: str,
        path: str,
        ceiling: int,
        *,
        review_by: date | None = None,
    ) -> ExceptionEntry:
        return ExceptionEntry(
            rule=rule,
            path=path,
            ceiling=ceiling,
            owner="architecture",
            reason="Temporary test debt.",
            review_by=review_by or TODAY + timedelta(days=30),
        )

    def evaluate(
        self,
        paths: tuple[str, ...],
        exceptions: tuple[ExceptionEntry, ...] = (),
        *,
        tracked_paths: tuple[str, ...] = (),
    ):
        return evaluate_architecture(
            self.root,
            CONFIG,
            exceptions,
            tuple(sorted(paths)),
            tracked_paths=tuple(sorted(tracked_paths)),
            today=TODAY,
        )

    def test_source_line_boundaries_are_800_801_1000_and_1001(self) -> None:
        paths = tuple(
            self.write_source(f"arbitrary/new/path/lines_{line_count}.py", line_count)
            for line_count in (800, 801, 1000, 1001)
        )

        report = self.evaluate(paths)

        warning_paths = {
            finding.path for finding in report.warnings if finding.rule == "source_file_lines"
        }
        error_paths = {
            finding.path for finding in report.errors if finding.rule == "source_file_lines"
        }
        self.assertEqual(
            warning_paths,
            {
                "arbitrary/new/path/lines_801.py",
                "arbitrary/new/path/lines_1000.py",
                "arbitrary/new/path/lines_1001.py",
            },
        )
        self.assertEqual(error_paths, {"arbitrary/new/path/lines_1001.py"})

        repository_config = load_architecture_config(PROJECT_ROOT)
        self.assertEqual(
            (
                repository_config.source_line_warning,
                repository_config.source_line_hard_limit,
                repository_config.package_direct_child_review,
            ),
            (1000, 1300, 20),
        )
        live_paths = tuple(
            self.write_source(f"live/path/lines_{line_count}.py", line_count)
            for line_count in (1000, 1001, 1300, 1301)
        )
        live_report = evaluate_architecture(
            self.root,
            repository_config,
            (),
            tuple(sorted(live_paths)),
            today=TODAY,
        )
        self.assertEqual(
            {item.path for item in live_report.warnings if item.rule == "source_file_lines"},
            {
                "live/path/lines_1001.py",
                "live/path/lines_1300.py",
                "live/path/lines_1301.py",
            },
        )
        self.assertEqual(
            {item.path for item in live_report.errors if item.rule == "source_file_lines"},
            {"live/path/lines_1301.py"},
        )

    def test_exact_line_exception_suppresses_only_error_not_warning(self) -> None:
        path = self.write_source("generated/large.generated.py", 1001)
        exception = self.exception("tracked_generated_source", path, 1001)

        report = self.evaluate((path,), (exception,), tracked_paths=(path,))

        self.assertFalse(report.errors)
        self.assertEqual(len(report.warnings), 1)
        self.assertEqual(report.warnings[0].path, path)

    def test_generated_source_exception_requires_git_tracked_provenance(self) -> None:
        path = self.write_source("generated/untracked.generated.py", 1001)
        exception = self.exception("tracked_generated_source", path, 1001)

        report = self.evaluate((path,), (exception,))

        self.assertIn(
            "is not a git-tracked source path",
            "\n".join(finding.message for finding in report.errors),
        )

    def test_legacy_python_fanout_budgets_do_not_waive_strict_directory_limits(self) -> None:
        paths: list[str] = []
        for child_count in (16, 17, 20, 32, 33):
            paths.extend(self.make_package(f"packages/p{child_count}", module_count=child_count))

        report = self.evaluate(tuple(paths))

        error_paths = {
            finding.path for finding in report.errors if finding.rule == "package_direct_children"
        }
        self.assertEqual(
            error_paths,
            {"packages/p17", "packages/p20", "packages/p32", "packages/p33"},
        )

        exceptions = tuple(
            self.exception("package_direct_children", f"packages/p{count}", count)
            for count in (17, 20, 32, 33)
        )
        waived_report = self.evaluate(tuple(paths), exceptions)
        self.assertEqual(
            {(finding.rule, finding.path) for finding in waived_report.errors},
            {("directory_entries", f"packages/p{count}") for count in (20, 32, 33)},
        )
        self.assertEqual(
            {
                finding.path
                for finding in waived_report.warnings
                if finding.rule == "package_direct_children"
            },
            {"packages/p17", "packages/p20", "packages/p32", "packages/p33"},
        )

    def test_package_shape_classifies_hub_leaf_mixed_and_neutral(self) -> None:
        paths = (
            self.make_package("packages/hub", child_package_count=1)
            + self.make_package("packages/leaf", module_count=1)
            + self.make_package("packages/mixed", module_count=1, child_package_count=1)
            + self.make_package("packages/neutral", include_main=True)
        )
        paths += (
            self.write_source("packages/namespace_mixed/__init__.py"),
            self.write_source("packages/namespace_mixed/direct.py"),
            self.write_source("packages/namespace_mixed/namespace/child.py"),
        )

        packages = {
            package.path: package for package in inspect_python_packages(tuple(sorted(paths)))
        }

        self.assertEqual(packages["packages/hub"].shape, "hub")
        self.assertEqual(packages["packages/leaf"].shape, "leaf")
        self.assertEqual(packages["packages/mixed"].shape, "mixed")
        self.assertEqual(packages["packages/neutral"].shape, "neutral")
        self.assertEqual(packages["packages/namespace_mixed"].shape, "mixed")
        self.assertEqual(
            packages["packages/namespace_mixed"].child_packages,
            ("namespace",),
        )
        report = self.evaluate(paths)
        self.assertEqual(
            {finding.path for finding in report.errors if finding.rule == "package_shape"},
            {"packages/mixed", "packages/namespace_mixed"},
        )

        self.assertEqual(
            {finding.message for finding in report.errors if finding.rule == "package_shape"},
            {"legacy Python-package check: mixed hub/leaf package is forbidden"},
        )

    def test_strict_directory_limit_counts_every_owned_file_type_and_dotfile(self) -> None:
        paths = [self.write_source(f"future/ui/item-{index}.ts") for index in range(18)]
        paths += [
            self.write_source("future/ui/settings.json"),
            self.write_source("future/ui/.keep"),
        ]
        accepted = self.evaluate(tuple(paths))
        self.assertFalse(accepted.errors)
        self.assertEqual(accepted.packages, ())
        repository_config = load_architecture_config(PROJECT_ROOT)
        self.assertFalse(
            evaluate_architecture(
                self.root, repository_config, (), tuple(sorted(paths)), today=TODAY
            ).errors
        )
        paths.append(self.write_source("future/ui/icon.svg"))
        rejected = self.evaluate(tuple(paths))
        self.assertEqual(
            [(finding.rule, finding.path) for finding in rejected.errors],
            [("directory_entries", "future/ui")],
        )
        live_rejected = evaluate_architecture(
            self.root, repository_config, (), tuple(sorted(paths)), today=TODAY
        )
        self.assertEqual(
            [(finding.rule, finding.path) for finding in live_rejected.errors],
            [("directory_entries", "future/ui")],
        )
        directory = next(item for item in rejected.directories if item.path == "future/ui")
        self.assertEqual(directory.entry_count, 21)
        self.assertIn(".keep", directory.files)

    def test_strict_shape_includes_non_python_child_directories(self) -> None:
        paths = (
            self.write_source("mixed/__init__.py"),
            self.write_source("mixed/owner.py"),
            self.write_source("mixed/browser/view.ts"),
        )
        report = self.evaluate(paths)
        self.assertEqual(report.packages[0].shape, "leaf")
        self.assertEqual(
            [(finding.rule, finding.path) for finding in report.errors],
            [("directory_shape", "mixed")],
        )
        directory = next(item for item in report.directories if item.path == "mixed")
        self.assertEqual(directory.directories, ("browser",))
        self.assertEqual(directory.entry_count, 3)

    def test_directory_entry_exception_is_exact_and_does_not_waive_shape(self) -> None:
        paths = tuple(
            self.write_source(f"{directory}/item-{index}.ts")
            for directory in ("approved", "unrelated", "approved/child")
            for index in range(21 if directory != "approved" else 20)
        )
        report = self.evaluate(paths, (self.exception("directory_entries", "approved", 21),))
        self.assertEqual(
            {(finding.rule, finding.path) for finding in report.errors},
            {
                ("directory_shape", "approved"),
                ("directory_entries", "unrelated"),
                ("directory_entries", "approved/child"),
            },
        )

    def test_directory_entry_exception_fails_on_count_change_resolution_and_missing_path(
        self,
    ) -> None:
        for count, ceiling, expected in (
            (21, 21, None),
            (22, 21, "records 21 owned immediate entries but current count is 22"),
            (21, 22, "records 22 owned immediate entries but current count is 21"),
            (20, 20, "is resolved at 20 owned immediate entries"),
            (0, 21, "does not target an owned directory"),
        ):
            with self.subTest(count=count, ceiling=ceiling):
                paths = tuple(self.write_source(f"approved/item-{i}.ts") for i in range(count))
                report = self.evaluate(
                    paths, (self.exception("directory_entries", "approved", ceiling),)
                )
                if expected is None:
                    self.assertFalse(report.errors)
                else:
                    self.assertIn(expected, "\n".join(item.message for item in report.errors))
                    if count > 20:
                        self.assertIn("directory_entries", {item.rule for item in report.errors})

    def test_directory_entry_exception_expires_without_weakening_the_strict_limit(self) -> None:
        paths = tuple(self.write_source(f"approved/item-{i}.ts") for i in range(21))
        report = self.evaluate(
            paths,
            (
                self.exception(
                    "directory_entries", "approved", 21, review_by=TODAY - timedelta(days=1)
                ),
            ),
        )
        self.assertEqual(
            {item.rule for item in report.errors}, {"exception_ledger", "directory_entries"}
        )
        self.assertIn("expired", "\n".join(item.message for item in report.errors))

    def test_python_conventions_only_waive_mixing_and_still_count_toward_fifteen(self) -> None:
        # Method name preserved for test-tiers.toml inventory digest stability through Gate 2.
        paths = [self.write_source("hub/__init__.py"), self.write_source("hub/__main__.py")]
        paths += [self.write_source(f"hub/child-{index}/schema.json") for index in range(18)]
        self.assertFalse(self.evaluate(tuple(paths)).errors)
        paths.append(self.write_source("hub/child-18/schema.json"))
        report = self.evaluate(tuple(paths))
        self.assertEqual(
            [(finding.rule, finding.path) for finding in report.errors],
            [("directory_entries", "hub")],
        )

    def test_root_metadata_mixing_remains_visible_until_exact_policy_review(self) -> None:
        paths = (self.write_source("README.md"), self.write_source("new/tree/manifest.json"))
        report = self.evaluate(paths)
        self.assertEqual(
            [(finding.rule, finding.path) for finding in report.errors],
            [("directory_shape", ".")],
        )
        self.assertEqual({item.path for item in report.directories}, {".", "new", "new/tree"})
        self.assertIn("require exact policy review", report.errors[0].message)

    def test_dunder_main_is_structural_for_shape_but_still_line_checked(self) -> None:
        paths = list(self.make_package("packages/entrypoint"))
        paths.append(self.write_source("packages/entrypoint/__main__.py", 1001))

        report = self.evaluate(tuple(paths))

        package = next(
            package for package in report.packages if package.path == "packages/entrypoint"
        )
        self.assertEqual(package.shape, "neutral")
        self.assertEqual(package.direct_child_count, 0)
        self.assertIn(
            "packages/entrypoint/__main__.py",
            {finding.path for finding in report.errors},
        )

    def test_reviewed_metadata_conventions_require_exact_directory_and_filename(self) -> None:
        conventions = {
            ".": "README.md",
            ".github": "SECURITY.md",
            "docs/adr": "README.md",
            "docs/release": "0.1.0rc1-web-shell-integration-v2.md",
            "shell/web": "vite.config.ts",
        }
        paths = []
        for directory, filename in conventions.items():
            parent = Path(directory)
            paths.append(self.write_source((parent / filename).as_posix()))
            paths.append(self.write_source((parent / "child/manifest.json").as_posix()))
        reviewed = evaluate_architecture(
            self.root, CONFIG, (), tuple(paths), today=date(2026, 9, 18)
        )
        self.assertFalse(reviewed.errors)

        for directory in conventions:
            paths.append(self.write_source((Path(directory) / "unreviewed.md").as_posix()))
        paths.extend(
            (
                self.write_source("copy/shell/web/vite.config.ts"),
                self.write_source("copy/shell/web/child/manifest.json"),
                self.write_source(".github/child/SECURITY.md"),
                self.write_source(".github/child/nested/manifest.json"),
            )
        )
        rejected = evaluate_architecture(
            self.root, CONFIG, (), tuple(paths), today=date(2026, 9, 18)
        )
        self.assertEqual(
            {item.path for item in rejected.errors if item.rule == "directory_shape"},
            {*conventions, "copy/shell/web", ".github/child"},
        )

    def test_reviewed_metadata_conventions_preserve_width_and_source_checks(self) -> None:
        paths = [
            self.write_source("shell/web/vite.config.ts", 1001),
            self.write_source("shell/web/README.md"),
        ]
        paths.extend(
            self.write_source(f"shell/web/child-{index}/manifest.json") for index in range(19)
        )
        report = evaluate_architecture(self.root, CONFIG, (), tuple(paths), today=date(2026, 9, 18))
        self.assertEqual(
            {(item.rule, item.path) for item in report.errors},
            {
                ("directory_entries", "shell/web"),
                ("source_file_lines", "shell/web/vite.config.ts"),
            },
        )

    def test_reviewed_metadata_conventions_apply_only_during_the_approved_window(self) -> None:
        paths = (self.write_source("README.md"), self.write_source("src/manifest.json"))
        for today, expected_rules in (
            (date(2026, 9, 17), ["directory_shape"]),
            (date(2026, 9, 18), []),
            (date(2026, 12, 15), []),
            (date(2026, 12, 16), []),
            (date(2027, 6, 1), []),
        ):
            with self.subTest(today=today):
                report = evaluate_architecture(self.root, CONFIG, (), paths, today=today)
                self.assertEqual([item.rule for item in report.errors], expected_rules)

    def test_new_arbitrary_source_path_is_discovered_without_a_catalog(self) -> None:
        path = self.write_source("future/surface/unknown/widget.tsx", 1001)

        report = self.evaluate((path,))

        self.assertEqual([source.path for source in report.sources], [path])
        self.assertEqual({finding.path for finding in report.errors}, {path})

    def test_homebrew_mixed_layout_exception_is_exact_bounded_and_expires(self) -> None:
        root = "branespace/app/runtime/custody"
        names = (
            "adoption",
            "application",
            "application_guard",
            "direct_repair",
            "direct_update",
            "handoff",
            "native_resume",
            "personal_backup",
            "receiver",
            "record_activation",
            "registration_update",
            "registrations",
            "storage",
            "updates",
        )
        paths = tuple(self.write_source(f"{root}/{name}.py") for name in names) + (
            self.write_source(f"{root}/__init__.py"),
            self.write_source(f"{root}/homebrew/__init__.py"),
        )

        def evaluate(extra=(), today=date(2026, 10, 26), exceptions=()):
            return evaluate_architecture(self.root, CONFIG, exceptions, paths + extra, today=today)

        self.assertFalse(evaluate().errors)
        self.assertFalse(evaluate(today=date(2026, 12, 15)).errors)
        self.assertFalse(evaluate(today=date(2026, 12, 16)).errors)
        self.assertFalse(evaluate(today=date(2027, 5, 15)).errors)
        for extra in ("foreign.py", "other/__init__.py"):
            with self.subTest(extra=extra):
                added = (self.write_source(f"{root}/{extra}"),)
                rules = {item.rule for item in evaluate(added).errors}
                self.assertTrue({"directory_shape", "package_shape"} <= rules)
        overflow = tuple(self.write_source(f"{root}/extra_{index}.py") for index in range(5))
        self.assertTrue(
            {"directory_shape", "package_shape", "directory_entries"}
            <= {item.rule for item in evaluate(overflow).errors}
        )
        for today in (date(2026, 10, 25), date(2027, 5, 16)):
            with self.subTest(today=today):
                rules = {item.rule for item in evaluate(today=today).errors}
                self.assertTrue({"directory_shape", "package_shape"} <= rules)
        self.write_source(f"{root}/storage.py", 1001)
        self.assertEqual({item.rule for item in evaluate().errors}, {"source_file_lines"})

    def test_git_discovery_includes_tracked_and_untracked_but_not_ignored(self) -> None:
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / ".gitignore").write_text("ignored/\n*.generated.py\n", encoding="utf-8")
        tracked = self.write_source("generated/tracked.generated.py")
        untracked = self.write_source("new/untracked.py")
        ignored = self.write_source("ignored/omitted.py")
        subprocess.run(["git", "add", "-f", tracked], cwd=self.root, check=True)

        owned_paths = git_owned_paths(self.root)
        tracked_paths = git_tracked_paths(self.root)

        self.assertIn(tracked, owned_paths)
        self.assertIn(untracked, owned_paths)
        self.assertNotIn(ignored, owned_paths)
        self.assertIn(tracked, tracked_paths)
        self.assertNotIn(untracked, tracked_paths)
        self.assertNotIn(ignored, tracked_paths)

    def test_source_symlink_fails_closed(self) -> None:
        target = self.write_source("targets/real.py")
        symlink = self.root / "links/source.py"
        symlink.parent.mkdir(parents=True)
        symlink.symlink_to(self.root / target)

        report = self.evaluate(("links/source.py", target))

        self.assertEqual(
            [
                (finding.rule, finding.path)
                for finding in report.errors
                if finding.rule == "source_symlink"
            ],
            [("source_symlink", "links/source.py")],
        )

    def test_line_exception_fails_on_growth_reduction_resolution_and_missing_path(
        self,
    ) -> None:
        grown = self.write_source("debt/grown.py", 1002)
        reduced = self.write_source("debt/reduced.py", 1001)
        resolved = self.write_source("debt/resolved.py", 1000)
        exceptions = (
            self.exception("source_file_lines", grown, 1001),
            self.exception("source_file_lines", reduced, 1002),
            self.exception("source_file_lines", resolved, 1000),
            self.exception("source_file_lines", "debt/missing.py", 1001),
        )

        report = self.evaluate((grown, reduced, resolved), exceptions)
        messages = "\n".join(finding.message for finding in report.errors)

        self.assertIn("records 1001 lines but current count is 1002", messages)
        self.assertIn("records 1002 lines but current count is 1001", messages)
        self.assertIn("is resolved at 1000 lines", messages)
        self.assertIn("does not target an owned source file", messages)

    def test_package_exception_fails_on_changed_resolved_and_missing_package(
        self,
    ) -> None:
        paths = self.make_package("packages/changed", module_count=18) + self.make_package(
            "packages/resolved", module_count=16
        )
        exceptions = (
            self.exception("package_direct_children", "packages/changed", 17),
            self.exception("package_direct_children", "packages/resolved", 16),
            self.exception("package_direct_children", "packages/missing", 17),
        )

        report = self.evaluate(paths, exceptions)
        messages = "\n".join(finding.message for finding in report.errors)

        self.assertIn("records 17 direct children but current count is 18", messages)
        self.assertIn("is resolved at 16 direct children", messages)
        self.assertIn("does not target an owned Python package", messages)

    def test_exception_review_date_must_be_current_and_within_maximum(self) -> None:
        path = self.write_source("debt/large.py", 1001)
        exceptions = (
            self.exception(
                "source_file_lines",
                path,
                1001,
                review_by=TODAY - timedelta(days=1),
            ),
        )
        expired = self.evaluate((path,), exceptions)
        self.assertIn("expired", "\n".join(item.message for item in expired.errors))

        too_distant_exception = self.exception(
            "source_file_lines",
            path,
            1001,
            review_by=TODAY + timedelta(days=181),
        )
        too_distant = self.evaluate((path,), (too_distant_exception,))
        self.assertIn(
            "exceeds the 180-day maximum",
            "\n".join(item.message for item in too_distant.errors),
        )

    def test_exception_ledger_rejects_globs_traversal_duplicates_and_aliases(
        self,
    ) -> None:
        invalid_paths = ("../outside.py", "/absolute.py", "tests/*.py", "tests//file.py")
        for index, invalid_path in enumerate(invalid_paths):
            with self.subTest(path=invalid_path):
                ledger = self.root / f"invalid-{index}.toml"
                ledger.write_text(
                    _ledger_text(
                        [
                            (
                                "source_file_lines",
                                invalid_path,
                                1001,
                                "architecture",
                                "Temporary debt.",
                                TODAY,
                            )
                        ]
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ArchitecturePolicyInputError):
                    load_exception_ledger(ledger)

        duplicate_ledger = self.root / "duplicates.toml"
        duplicate_entry = (
            "source_file_lines",
            "tests/large.py",
            1001,
            "architecture",
            "Temporary debt.",
            TODAY,
        )
        duplicate_ledger.write_text(
            _ledger_text([duplicate_entry, duplicate_entry]),
            encoding="utf-8",
        )
        with self.assertRaises(ArchitecturePolicyInputError):
            load_exception_ledger(duplicate_ledger)

        alias_ledger = self.root / "aliases.toml"
        alias_ledger.write_text(
            _ledger_text(
                [
                    duplicate_entry,
                    (
                        "tracked_generated_source",
                        "tests/large.py",
                        1001,
                        "architecture",
                        "Generated debt.",
                        TODAY,
                    ),
                ]
            ),
            encoding="utf-8",
        )
        with self.assertRaises(ArchitecturePolicyInputError):
            load_exception_ledger(alias_ledger)

        shape_ledger = self.root / "shape.toml"
        shape_ledger.write_text(
            _ledger_text(
                [
                    (
                        "package_shape",
                        "packages/mixed",
                        2,
                        "architecture",
                        "Mixed package.",
                        TODAY,
                    )
                ]
            ),
            encoding="utf-8",
        )
        with self.assertRaises(ArchitecturePolicyInputError):
            load_exception_ledger(shape_ledger)

    def test_exception_candidate_render_is_deterministic_and_does_not_write(
        self,
    ) -> None:
        source = self.write_source("future/large.py", 1001)
        package_paths = self.make_package("future/wide", module_count=17)
        report = self.evaluate((source, *package_paths))

        candidate = render_exception_candidates(report, CONFIG, today=TODAY)

        self.assertIn('path = "future/large.py"', candidate)
        self.assertIn('path = "future/wide"', candidate)
        self.assertIn("review_by = 2027-01-22", candidate)
        self.assertEqual(sorted(self.root.rglob("*.toml")), [])

    def test_empty_exception_candidate_render_is_a_loadable_ledger(self) -> None:
        report = self.evaluate((self.write_source("small.py"),))
        candidate = render_exception_candidates(report, CONFIG, today=TODAY)
        ledger = self.root / "architecture-exceptions.toml"
        ledger.write_text(candidate, encoding="utf-8")

        self.assertEqual(load_exception_ledger(ledger), ())

    def test_exception_candidates_escape_unusual_git_path_characters(self) -> None:
        path = self.write_source('odd/quote"name\t.py', 1001)
        report = self.evaluate((path,))
        candidate = render_exception_candidates(report, CONFIG, today=TODAY)
        ledger = self.root / "architecture-exceptions.toml"
        ledger.write_text(candidate, encoding="utf-8")

        entries = load_exception_ledger(ledger)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].path, path)


def _ledger_text(
    entries: list[tuple[str, str, int, str, str, date]],
) -> str:
    lines = ["version = 1"]
    for rule, path, ceiling, owner, reason, review_by in entries:
        lines.extend(
            [
                "",
                "[[exceptions]]",
                f'rule = "{rule}"',
                f'path = "{path}"',
                f"ceiling = {ceiling}",
                f'owner = "{owner}"',
                f'reason = "{reason}"',
                f"review_by = {review_by.isoformat()}",
            ]
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    unittest.main()
