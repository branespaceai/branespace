"""Shell orchestration failures remain diagnosable and never reuse prior outputs."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.repository.repository_paths import REPOSITORY_ROOT
from tools.web_shell.legal.web_shell_legal_support import LegalInputError
from tools.web_shell.windows.pipeline import shell


class ShellBuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.node, self.npm = self.root / "node", self.root / "npm-cli.js"
        self.node.write_bytes(b"inert-node")
        self.npm.write_bytes(b"inert-npm")

    def prepare(self, output, cache=None):
        return shell.prepare(
            repository=REPOSITORY_ROOT,
            core_commit="a" * 40,
            node=self.node,
            npm_cli=self.npm,
            npm_cache=cache,
            output=output,
        )

    def test_existing_output_is_preserved_before_any_tool_runs(self):
        output = self.root / "prior"
        output.mkdir()
        (output / "failure.json").write_bytes(b"prior evidence")
        with (
            patch.object(shell, "verify_exact_pinned_worktree"),
            patch.object(shell, "_capture_host_toolchain") as capture,
            self.assertRaises(FileExistsError),
        ):
            self.prepare(output)
        capture.assert_not_called()
        self.assertEqual((output / "failure.json").read_bytes(), b"prior evidence")

    def test_failure_records_stage_and_type_without_reflecting_child_message(self):
        output = self.root / "failed"
        with (
            patch.object(shell, "verify_exact_pinned_worktree"),
            patch.object(shell, "_capture_host_toolchain", return_value=SimpleNamespace()),
            patch.object(shell, "_prime_cache", side_effect=OSError("private-input-marker")),
            self.assertRaises(OSError),
        ):
            self.prepare(output)
        self.assertEqual(
            json.loads((output / "failure.json").read_bytes()),
            {"qualified": False, "phase": "public-dependency-cache", "error_type": "OSError"},
        )
        self.assertFalse((output / "result.json").exists())

    def test_nonregistry_lock_refuses_before_network_or_cache_creation(self):
        repository = self.root / "source"
        web = repository / "shell/web"
        web.mkdir(parents=True)
        original = REPOSITORY_ROOT / "shell/web"
        (web / "package.json").write_bytes((original / "package.json").read_bytes())
        lock = json.loads((original / "package-lock.json").read_bytes())
        next(entry for name, entry in lock["packages"].items() if name)["resolved"] = (
            "https://unselected.example/package.tgz"
        )
        (web / "package-lock.json").write_text(json.dumps(lock))
        output = self.root / "capture"
        output.mkdir()
        with patch.object(shell, "run_process_with_logged_output") as run:
            with self.assertRaises(LegalInputError):
                shell._prime_cache(repository, self.node, self.npm, output)
            run.assert_not_called()
        self.assertEqual(list(output.iterdir()), [])

    def test_failed_cache_command_retains_log_without_credentials_or_lifecycle_scripts(self):
        output = self.root / "capture"
        output.mkdir()

        def failed(arguments, **options):
            self.assertIn("--ignore-scripts", arguments)
            self.assertIn("--no-audit", arguments)
            environment = options["environment"]
            self.assertNotIn("NPM_TOKEN", environment)
            self.assertNotIn("ESIGNER_PASSWORD", environment)
            self.assertEqual(environment["NPM_CONFIG_FETCH_RETRIES"], "0")
            for key in ("NPM_CONFIG_USERCONFIG", "NPM_CONFIG_GLOBALCONFIG"):
                self.assertEqual(Path(environment[key]).read_bytes(), b"")
            os.write(options["log_descriptor"], b"retained child diagnostic\n")
            return SimpleNamespace(returncode=7)

        with (
            patch.dict(os.environ, {"NPM_TOKEN": "test-only", "ESIGNER_PASSWORD": "test-only"}),
            patch.object(shell, "run_process_with_logged_output", side_effect=failed) as run,
            self.assertRaises(ReleaseValidationError),
        ):
            shell._prime_cache(REPOSITORY_ROOT, self.node, self.npm, output)
        run.assert_called_once()
        self.assertEqual((output / "cache-fill.log").read_bytes(), b"retained child diagnostic\n")
