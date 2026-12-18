"""CI scope against real Git history, including cumulative and unavailable changes."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

from tools.repository import ci_scope


def _git(root, *arguments):
    return subprocess.check_output(
        ["git", *arguments], cwd=root, stderr=subprocess.PIPE, text=True, timeout=10
    ).strip()


def _write(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _commit(root):
    _git(root, "add", "--all")
    _git(root, "commit", "--quiet", "-m", "Disposable change")
    return _git(root, "rev-parse", "HEAD")


class CIScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        _git(cls.template, "init", "--initial-branch=main")
        _git(cls.template, "config", "user.name", "Disposable CI test")
        _git(cls.template, "config", "user.email", "ci@example.invalid")
        _write(cls.template, "README.md", "Initial documentation")
        _write(cls.template, "docs/design/example.md", "Initial design")
        _write(cls.template, "src/example.py", "SOURCE = 1")
        cls.base = _commit(cls.template)

    def setUp(self):
        temporary = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = shutil.copytree(self.template, temporary / "repo")
        self.git = partial(_git, self.root)
        self.write = partial(_write, self.root)
        self.commit = partial(_commit, self.root)

    def push_scope(self, head=None, base=None):
        head = head or self.git("rev-parse", "HEAD")
        return ci_scope.determine_scope(
            self.root, "push", {"before": base or self.base, "after": head}, head
        )

    def test_documentation_only_push_keeps_source_checks_without_runtime_matrix(self):
        self.write("docs/design/example.md", "Revised design")
        self.write(".github/SECURITY.md", "Revised policy")
        scope = self.push_scope(self.commit())
        self.assertFalse(scope.runtime_checks)
        self.assertIn("source-policy checks still run", scope.reason)

    def test_multiple_documentation_commits_do_not_require_runtime(self):
        self.write("README.md", "First documentation change")
        self.commit()
        self.write("docs/design/example.md", "Second documentation change")
        self.assertFalse(self.push_scope(self.commit()).runtime_checks)

    def test_code_in_an_earlier_pushed_commit_cannot_hide_behind_final_documentation(self):
        self.write("src/example.py", "SOURCE = 2")
        self.commit()
        self.write("README.md", "Last commit contains documentation only")
        self.assertTrue(self.push_scope(self.commit()).runtime_checks)

    def test_pull_request_compares_complete_merge_with_current_base(self):
        self.git("checkout", "-b", "topic")
        self.write("src/example.py", "SOURCE = 2")
        self.commit()
        self.write("docs/design/example.md", "Last topic commit is documentation")
        self.commit()
        self.git("checkout", "main")
        self.write("README.md", "Base advanced independently")
        base = self.commit()
        self.git("merge", "--no-ff", "topic", "-m", "Disposable merge")
        scope = ci_scope.determine_scope(
            self.root,
            "pull_request",
            {"pull_request": {"base": {"sha": base}}},
            self.git("rev-parse", "HEAD"),
        )
        self.assertTrue(scope.runtime_checks)

    def test_documentation_pull_request_does_not_include_unrelated_base_changes(self):
        self.git("checkout", "-b", "topic")
        self.write("README.md", "Topic documentation")
        self.commit()
        self.git("checkout", "main")
        self.write("src/example.py", "SOURCE = 2")
        base = self.commit()
        self.git("merge", "--no-ff", "topic", "-m", "Disposable merge")
        scope = ci_scope.determine_scope(
            self.root,
            "pull_request",
            {"pull_request": {"base": {"sha": base}}},
            self.git("rev-parse", "HEAD"),
        )
        self.assertFalse(scope.runtime_checks)

    def test_non_markdown_docs_and_plugin_markdown_keep_runtime_checks(self):
        for name in (
            "LICENSING.md",
            "docs/release/locks/compatibility.json",
            "docs/examples/example.py",
            "plugins/example/SKILL.md",
            "shell/web/README.md",
            ".github/workflows/ci.yml",
        ):
            with self.subTest(path=name):
                self.write(name, "changed")
                self.assertTrue(self.push_scope(self.commit()).runtime_checks)
                self.git("reset", "--hard", self.base)

    def test_source_renamed_into_docs_is_still_a_source_change(self):
        self.git("mv", "src/example.py", "docs/design/source.md")
        self.assertTrue(self.push_scope(self.commit()).runtime_checks)

    def test_deleted_documentation_remains_documentation_only(self):
        self.git("rm", "docs/design/example.md")
        self.assertFalse(self.push_scope(self.commit()).runtime_checks)

    def test_newline_in_a_filename_does_not_hide_runtime_changes(self):
        self.write("docs/design/note.md\nsource.py", "SOURCE = 2")
        self.assertTrue(self.push_scope(self.commit()).runtime_checks)

    def test_empty_change_is_conservatively_full(self):
        self.assertTrue(self.push_scope().runtime_checks)

    def test_initial_branch_and_missing_history_are_conservatively_full(self):
        self.write("README.md", "Documentation only")
        head = self.commit()
        for base in ("0" * 40, "a" * 40):
            with self.subTest(base=base):
                self.assertTrue(self.push_scope(head, base).runtime_checks)

    def test_explicit_and_unknown_events_keep_requested_checks(self):
        for event_name in ("workflow_dispatch", "schedule", "", "pull_request_target"):
            with self.subTest(event=event_name):
                self.assertTrue(
                    ci_scope.determine_scope(self.root, event_name, {}, self.base).runtime_checks
                )

    def test_mismatched_or_malformed_event_never_skips(self):
        self.write("README.md", "Documentation only")
        head = self.commit()
        events = (
            None,
            [],
            {},
            {"before": "--help", "after": head},
            {"before": self.base, "after": self.base},
            {"before": self.base, "after": head, "deleted": True},
        )
        for event in events:
            with self.subTest(event=event):
                self.assertTrue(
                    ci_scope.determine_scope(self.root, "push", event, head).runtime_checks
                )
        self.assertTrue(
            ci_scope.determine_scope(
                self.root, "push", {"before": head, "after": self.base}, self.base
            ).runtime_checks
        )
        self.assertTrue(
            ci_scope.determine_scope(
                self.root, "pull_request", {"pull_request": {"base": None}}, head
            ).runtime_checks
        )

    def test_git_timeout_is_not_documentation_success(self):
        with patch.object(ci_scope, "_git", side_effect=subprocess.TimeoutExpired("git", 30)):
            self.assertTrue(self.push_scope(self.base).runtime_checks)

    def test_cli_appends_boolean_output_from_real_event(self):
        self.write("README.md", "Documentation only")
        head = self.commit()
        event = self.root / "event.json"
        event.write_text(json.dumps({"before": self.base, "after": head}))
        output = self.root / "output"
        output.write_text("existing=value\n")
        result = self.invoke(event, output, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.read_text(), "existing=value\nruntime_checks=false\n")

    def test_cli_unreadable_event_keeps_runtime_checks(self):
        event, output = self.root / "missing-event", self.root / "output"
        result = self.invoke(event, output, self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.read_text(), "runtime_checks=true\n")

    def test_cli_writes_shadow_telemetry_summary_without_altering_github_output(self):
        # Authoritative mode must never invoke shadow rendering even if GITHUB_STEP_SUMMARY is set.
        self.write("LICENSING.md", "Updated licensing notice")
        head = self.commit()
        event = self.root / "event.json"
        event.write_text(json.dumps({"before": self.base, "after": head}))
        output = self.root / "output"
        output.write_text("existing=value\n")
        summary = self.root / "step-summary.md"
        with (
            patch.object(ci_scope, "render_shadow_scope_summary", side_effect=RuntimeError("boom")),
            patch.dict(
                os.environ,
                {
                    "GITHUB_EVENT_PATH": str(event),
                    "GITHUB_OUTPUT": str(output),
                    "GITHUB_EVENT_NAME": "push",
                    "GITHUB_SHA": head,
                    "GITHUB_STEP_SUMMARY": str(summary),
                },
            ),
            contextlib.chdir(self.root),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(ci_scope.main([]), 0)
            self.assertEqual(ci_scope.main(["--shadow-summary"]), 0)
        self.assertEqual(output.read_text(), "existing=value\nruntime_checks=true\n")
        self.assertFalse(summary.exists())

        # Dedicated --shadow-summary mode records base, head, attempt, and distinct job predictions
        # without touching GITHUB_OUTPUT.
        shadow = self.invoke(event, output, head, summary=summary, extra_args=("--shadow-summary",))
        self.assertEqual(shadow.returncode, 0, shadow.stderr)
        self.assertEqual(output.read_text(), "existing=value\nruntime_checks=true\n")
        rendered = summary.read_text(encoding="utf-8")
        self.assertIn("Informational shadow telemetry only (Step 2E-A)", rendered)
        self.assertIn(f"`{self.base}` -> `{head}`", rendered)
        self.assertIn("| `legal_and_locks` | 1 |", rendered)
        self.assertIn("| `shell-web` | `true` |", rendered)
        self.assertIn("| `linux-packages` | `true` |", rendered)

        # Verify presenter fixture vs Linux package rehearsal produce distinct shadow job choices.
        presenter_jobs = ci_scope.predict_shadow_jobs(
            ("tests/fixtures/governance/web_shell_presenter_proof_v1.json",)
        )
        linux_jobs = ci_scope.predict_shadow_jobs(
            ("tests/system/package_managers/rehearse_package_service.py",)
        )
        self.assertTrue(presenter_jobs["shell-web"])
        self.assertFalse(presenter_jobs["linux-packages"])
        self.assertFalse(linux_jobs["shell-web"])
        self.assertTrue(linux_jobs["linux-packages"])
        self.assertNotEqual(presenter_jobs, linux_jobs)

        unwritable_summary = self.root / "missing-dir" / "summary.md"
        fallback = self.invoke(
            event, output, head, summary=unwritable_summary, extra_args=("--shadow-summary",)
        )
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(output.read_text(), "existing=value\nruntime_checks=true\n")

    def invoke(self, event, output, head, *, summary=None, extra_args=()):
        env = {
            **os.environ,
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_SHA": head,
            "GITHUB_RUN_ATTEMPT": "2",
        }
        if summary is None:
            env.pop("GITHUB_STEP_SUMMARY", None)
        else:
            env["GITHUB_STEP_SUMMARY"] = str(summary)
        return subprocess.run(
            [sys.executable, "-I", "-B", str(Path(ci_scope.__file__).resolve()), *extra_args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )


if __name__ == "__main__":
    unittest.main()
