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
from tools.web_shell.distribution import web_shell_candidate_preparation as preparation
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
            patch.object(shell, "_copy_node_toolchain", return_value=(self.node, self.npm)),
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


class BuildHostTests(unittest.TestCase):
    def capture(self, platform, *, allow_linux=True, glibc=b"2.39\n", node_version=b"v24.16.0\n"):
        outputs = [
            node_version,
            b"11.13.0\n",
            json.dumps({"platform": platform, "architecture": "x64"}).encode(),
            glibc,
        ]
        with (
            patch.object(preparation, "_version_output", side_effect=outputs),
            patch.object(
                preparation, "capture_tree", return_value=SimpleNamespace(tree_sha256="a" * 64)
            ),
        ):
            return preparation._capture_host_toolchain(
                Path("/node/bin/node"),
                Path("/node/lib/node_modules/npm/bin/npm-cli.js"),
                node_bytes=b"node",
                npm_bytes=b"npm",
                workspace=Path("/workspace"),
                capture_target=True,
                allow_linux=allow_linux,
            )

    def test_linux_node_records_its_real_build_target(self):
        host = self.capture("linux")
        self.assertEqual(host.build_target["platform"], "linux")
        self.assertEqual(host.build_target["architecture"], "x64")
        self.assertEqual(host.build_target["libc"], "glibc")

    def test_macos_candidate_path_still_refuses_linux(self):
        with self.assertRaises(preparation.WebShellCandidatePreparationError):
            self.capture("linux", allow_linux=False)
        self.assertIsNone(self.capture("darwin", allow_linux=False).build_target["libc"])

    def test_unobserved_libc_wrong_host_and_wrong_node_version_refuse(self):
        for platform, options in (
            ("linux", {"glibc": b""}),
            ("linux", {"glibc": b"unknown"}),
            ("win32", {}),
            ("linux", {"node_version": b"v22.0.0\n"}),
        ):
            with (
                self.subTest(platform=platform, options=options),
                self.assertRaises(preparation.WebShellCandidatePreparationError),
            ):
                self.capture(platform, **options)


@unittest.skipIf(os.name == "nt", "Hosted Shell builder uses a Unix Node distribution")
class NodeToolchainCaptureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "node"
        self.node = self.source / "bin/node"
        self.npm = self.source / "lib/node_modules/npm/bin/npm-cli.js"
        self.node.parent.mkdir(parents=True)
        self.npm.parent.mkdir(parents=True)
        self.node.write_bytes(b"selected node")
        self.npm.write_bytes(b"selected npm")

    def test_official_aliases_are_not_executable_build_inputs(self):
        alias = self.node.parent / "npm"
        alias.symlink_to("../lib/node_modules/npm/bin/npm-cli.js")
        node, npm = shell._copy_node_toolchain(self.node, self.npm, self.root)
        self.assertEqual(node.read_bytes(), self.node.read_bytes())
        self.assertEqual(npm.read_bytes(), self.npm.read_bytes())
        self.assertFalse((node.parent / "npm").exists())
        self.assertTrue(alias.is_symlink())

    def test_changed_alias_is_refused_without_following_it(self):
        (self.node.parent / "npm").symlink_to(self.root / "outside")
        with self.assertRaises(ReleaseValidationError):
            shell._copy_node_toolchain(self.node, self.npm, self.root)

    def test_unrecognized_symlink_is_refused_before_node_runs(self):
        (self.source / "unexpected").symlink_to(self.root / "outside")
        with self.assertRaises(LegalInputError):
            shell._copy_node_toolchain(self.node, self.npm, self.root)

    def test_output_inside_selected_node_distribution_is_refused_before_copy(self):
        output = self.source / "build"
        output.mkdir()
        with self.assertRaises(ReleaseValidationError):
            shell._copy_node_toolchain(self.node, self.npm, output)
        self.assertEqual(list(output.iterdir()), [])
