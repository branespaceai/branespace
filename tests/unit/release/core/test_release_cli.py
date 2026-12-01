from __future__ import annotations

import subprocess
import sys
import unittest

from tools.core_release import release
from tools.release_support import identity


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
