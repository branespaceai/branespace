from __future__ import annotations

import io
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from tools.core_release import release
from tools.release_support import identity, non_live


class ReleaseToolCliTests(unittest.TestCase):
    def test_parser_exposes_each_release_command_once(self) -> None:
        parser = release._build_parser()

        subparser_actions = tuple(
            action
            for action in parser._actions
            if isinstance(action, release.argparse._SubParsersAction)
        )
        self.assertEqual(len(subparser_actions), 1)
        self.assertEqual(
            tuple(subparser_actions[0].choices),
            (
                "validate",
                "non-live-tests",
                "regression",
                "build",
                "all",
                "smoke",
                "agentic-engine-tests",
                *("macos-computer-tests", "plugin-boundary-tests"),
                *("verify-rebuild", "create-core-legal", "verify-core-legal"),
                "install-dependencies",
                "install-server",
                "create-lock",
                "run-gate",
                "run-independent-gates",
                "web-shell-prepare-candidate",
                "web-shell-prepare-accessibility-review",
                "web-shell-acceptance",
                "create-audit",
                "verify-clean-pins",
                "create-tag-receipt",
                "verify-tag-receipt",
                "verify-lock",
                "verify-bundle",
                "bundle",
            ),
        )
        runtime_pin = "a" * 40
        self.assertEqual(
            parser.parse_args(("validate", "--runtime-pin", runtime_pin)).command,
            "validate",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "non-live-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--artifact-dir",
                    "/tmp/artifacts",
                )
            ).command,
            "non-live-tests",
        )
        self.assertEqual(parser.parse_args(("regression",)).command, "regression")
        self.assertEqual(
            parser.parse_args(
                (
                    "build",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "build",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "all",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "all",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "smoke",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "/tmp/release-artifacts",
                )
            ).command,
            "smoke",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "agentic-engine-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--artifact-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "agentic-engine-tests",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "macos-computer-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--artifact-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "macos-computer-tests",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-rebuild",
                    "--runtime-pin",
                    runtime_pin,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/rebuild-artifacts",
                )
            ).command,
            "verify-rebuild",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "create-lock",
                    "--runtime-pin",
                    runtime_pin,
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--ollama-provider-pin",
                    "f" * 40,
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--openai-provider-pin",
                    "9" * 40,
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--public-text-link-filter-pin",
                    "1" * 40,
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--agentic-engine-pin",
                    "b" * 40,
                    "--memory-repository",
                    "/tmp/memory",
                    "--memory-pin",
                    "c" * 40,
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--macos-computer-pin",
                    "d" * 40,
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--spatial-local-lexical-pin",
                    "3" * 40,
                    "--artifact-dir",
                    "/tmp/artifacts",
                    "--ollama-base-url",
                    "http://127.0.0.1:11434",
                    "--inference-model",
                    "qwen3.6:27b",
                    "--embedding-source-model",
                    "qwen3-embedding:4b",
                    "--embedding-target-model",
                    "qwen3-embedding:0.6b",
                    "--output",
                    "/tmp/compatibility-lock.json",
                )
            ).command,
            "create-lock",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "create-audit",
                    "--runtime-pin",
                    runtime_pin,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--evidence-dir",
                    "/tmp/evidence",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--memory-repository",
                    "/tmp/memory",
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--output",
                    "/tmp/acceptance-audit.json",
                )
            ).command,
            "create-audit",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-lock",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "/tmp/compatibility-lock.json",
                )
            ).command,
            "verify-lock",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-bundle",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--memory-repository",
                    "/tmp/memory",
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "/tmp/release-bundle",
                )
            ).command,
            "verify-bundle",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "bundle",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--artifact-dir",
                    "/tmp/artifacts",
                    "--evidence-dir",
                    "/tmp/evidence",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--ollama-provider-pin",
                    "f" * 40,
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--openai-provider-pin",
                    "9" * 40,
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--public-text-link-filter-pin",
                    "1" * 40,
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--agentic-engine-pin",
                    "b" * 40,
                    "--memory-repository",
                    "/tmp/memory",
                    "--memory-pin",
                    "c" * 40,
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--macos-computer-pin",
                    "d" * 40,
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--spatial-local-lexical-pin",
                    "3" * 40,
                    "--output-dir",
                    "/tmp/bundle",
                )
            ).command,
            "bundle",
        )

    def test_first_stable_non_live_scopes_execute_only_their_registered_phases(self) -> None:
        wheelhouse = Path("/private/tmp/test-qualified-wheels")
        artifacts = Path("/private/tmp/test-qualified-artifacts")
        home = Path("/private/tmp/test-qualified-home")
        runtime = "a" * 40
        args = (
            "non-live-tests",
            "--runtime-pin",
            runtime,
            "--dependency-wheelhouse",
            str(wheelhouse),
            "--artifact-dir",
            str(artifacts),
        )
        self.assertEqual(release._build_parser().parse_args(args).scope, "full")
        installed_python = Path("/private/tmp/test-installed-venv/bin/python")
        installed = Mock(python=installed_python)
        qualified = Mock(
            environment={
                "HOME": str(home),
                **non_live._TEST_CHILD_FIXED_ENVIRONMENT,
                **{k: str(home / v) for k, v in non_live._TEST_CHILD_PRIVATE_PATHS.items()},
            }
        )
        cases = (
            (
                "first-stable-blocking",
                [
                    ("validate",),
                    ("run", "fast", "-v", "--parallel"),
                    ("first-stable-focused", "-v", "--parallel"),
                ],
                [900, 2_700, 17_100],
            ),
            (
                "first-stable-remaining",
                [("first-stable-remaining", "-v", "--parallel")],
                [18_000],
            ),
        )
        for scope, commands, timeouts in cases:
            with (
                self.subTest(scope=scope),
                patch.object(non_live, "validate_release_inputs") as validate,
                patch.object(non_live, "qualified_dev_environment") as dev,
                patch.object(non_live, "qualified_artifact_dev_environment") as artifact,
                patch.object(non_live, "run_command") as run,
                redirect_stdout(io.StringIO()) as output,
                redirect_stderr(io.StringIO()) as progress,
            ):
                dev.return_value.__enter__.return_value = qualified
                artifact.return_value.__enter__.return_value = installed
                self.assertEqual(release.main((*args, "--scope", scope)), 0)
                self.assertEqual(
                    [item.args[0] for item in run.call_args_list],
                    [
                        (str(installed_python), "-B", "tools/repository/test_tiers.py", *command)
                        for command in commands
                    ],
                )
                self.assertTrue(all(item.kwargs["stream_output"] for item in run.call_args_list))
                self.assertEqual(
                    [item.kwargs["timeout_seconds"] for item in run.call_args_list], timeouts
                )
                if scope == "first-stable-blocking":
                    self.assertEqual(sum(timeouts) + non_live.AGGREGATE_ENVELOPE_SECONDS, 21_600)
                self.assertEqual(artifact.call_args.kwargs["artifact_directory"], artifacts)
                self.assertEqual(artifact.call_args.kwargs["runtime_pin"], runtime)
                self.assertEqual(artifact.call_args.kwargs["dependency_wheelhouse"], wheelhouse)
                self.assertEqual(validate.call_count, 2)
                self.assertEqual(
                    output.getvalue().strip(), f"Core non-live test scope {scope} passed."
                )
                self.assertIn(f"phase={commands[-1][0]} state=passed", progress.getvalue())

                run.reset_mock()
                run.side_effect = identity.ReleaseValidationError("release build command timed out")
                output.truncate(0)
                output.seek(0)
                self.assertEqual(release.main((*args, "--scope", scope)), 2)
                self.assertEqual(run.call_count, 1)
                self.assertIn("state=failed classification=timeout", progress.getvalue())
                self.assertEqual(output.getvalue(), "")
        with (
            patch.object(non_live, "CORE_VERSION", "0.1.0rc1"),
            patch.object(non_live, "qualified_dev_environment") as dev,
            redirect_stderr(io.StringIO()),
        ):
            for scope, _, _ in cases:
                self.assertEqual(release.main((*args, "--scope", scope)), 2)
            dev.assert_not_called()

    def test_documented_direct_script_invocation_loads_the_release_tool(self) -> None:
        completed = subprocess.run(
            (sys.executable, "tools/core_release/release.py", "--help"),
            cwd=identity.REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Validate, build, and smoke-test", completed.stdout)


if __name__ == "__main__":
    unittest.main()
