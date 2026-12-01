from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.core_release import release
from tools.release_gate_runner.coordinates import RolePaths
from tools.web_shell.acceptance.web_shell_acceptance import WebShellAcceptanceSpec


class ReleaseGateCliTests(unittest.TestCase):
    def test_parallel_schedule_preserves_the_canonical_gate_owners(self) -> None:
        import json
        from threading import Barrier, Lock

        from tools.release_gate_runner.batch import dispatch, independent_procedures
        from tools.release_gate_runner.coordinates import PROCEDURE_REGISTRY

        registry = json.loads(PROCEDURE_REGISTRY.read_bytes())
        gates = dict(independent_procedures(registry))
        expected = {
            name
            for name, item in registry["procedures"].items()
            if item["evidence_source"] == "direct" and item["details_kind"] == "generic"
        } - {"core_artifact_build", "pre_closeout_clean_source_worktrees"}
        self.assertEqual(gates.keys(), expected)
        self.assertTrue(gates["cli_sigint"])
        self.assertFalse(gates["adr_corpus"])
        barrier = Barrier(2, timeout=5)
        observed = []
        mutex = Lock()

        def run(gate: str, artifacts: bool) -> bool:
            barrier.wait()
            with mutex:
                observed.append((gate, artifacts))
            return True

        dispatch([("first", True), ("second", False)], 2, run)
        self.assertCountEqual(observed, [("first", True), ("second", False)])

    def test_parallel_gate_collection_stops_on_failure(self) -> None:
        from tools.release_foundation.errors import ReleaseValidationError
        from tools.release_gate_runner.batch import dispatch

        seen = []

        def fail(gate: str, needs_artifacts: bool) -> bool:
            seen.append(gate)
            return False

        with self.assertRaisesRegex(ReleaseValidationError, "canonical gate failures: first"):
            dispatch([("first", False), ("second", False)], 1, fail)
        self.assertEqual(seen, ["first"])
        with self.assertRaisesRegex(ReleaseValidationError, "one and four"):
            dispatch([], 0, fail)

    def test_web_shell_acceptance_cli_is_fixed_and_has_no_caller_runner(self) -> None:
        argv = (
            "web-shell-acceptance",
            "--runtime-pin",
            "a" * 40,
            "--compatibility-lock",
            "/private/tmp/lock.json",
            "--core-wheel",
            "/private/tmp/core.whl",
            "--core-artifact-directory",
            "/private/tmp/artifacts",
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--shell-archive",
            "/private/tmp/shell.tar.gz",
            "--shell-compatibility",
            "/private/tmp/shell-compatibility.json",
            "--expected-shell-compatibility-sha256",
            "sha256:" + ("b" * 64),
            "--node-executable",
            "/private/tmp/node",
            "--npm-cli",
            "/private/tmp/npm-cli.js",
            "--npm-cache",
            "/private/tmp/npm-cache",
            "--integration-contract",
            "/private/tmp/integration-v2.md",
            "--accessibility-review",
            "/private/tmp/accessibility.json",
            "--accessibility-review-signature",
            "/private/tmp/accessibility.sig",
            "--rollback-record",
            "/private/tmp/rollback.json",
            "--diagnostic-dir",
            "/private/tmp/diagnostics/cases",
            "--ollama-provider-repository",
            "/private/tmp/ollama",
            "--openai-provider-repository",
            "/private/tmp/openai",
            "--public-text-link-filter-repository",
            "/private/tmp/public-text",
            "--spatial-local-lexical-repository",
            "/private/tmp/spatial",
            "--agentic-engine-repository",
            "/private/tmp/agentic",
            "--memory-repository",
            "/private/tmp/memory",
            "--macos-computer-repository",
            "/private/tmp/computer",
            "--result",
            "/private/tmp/result.json",
        )
        with patch.object(
            release,
            "run_web_shell_acceptance",
            return_value=Path("/private/tmp/result.json"),
        ) as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            WebShellAcceptanceSpec(
                runtime_pin="a" * 40,
                compatibility_lock=Path("/private/tmp/lock.json"),
                core_wheel=Path("/private/tmp/core.whl"),
                core_artifact_directory=Path("/private/tmp/artifacts"),
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
                shell_archive=Path("/private/tmp/shell.tar.gz"),
                shell_compatibility=Path("/private/tmp/shell-compatibility.json"),
                expected_shell_compatibility_sha256="sha256:" + ("b" * 64),
                node_executable=Path("/private/tmp/node"),
                npm_cli=Path("/private/tmp/npm-cli.js"),
                npm_cache=Path("/private/tmp/npm-cache"),
                integration_contract=Path("/private/tmp/integration-v2.md"),
                accessibility_review=Path("/private/tmp/accessibility.json"),
                accessibility_review_signature=Path("/private/tmp/accessibility.sig"),
                rollback_record=Path("/private/tmp/rollback.json"),
                diagnostic_directory=Path("/private/tmp/diagnostics/cases"),
                repositories={
                    "ollama_provider": Path("/private/tmp/ollama"),
                    "openai_provider": Path("/private/tmp/openai"),
                    "public_text_link_filter": Path("/private/tmp/public-text"),
                    "spatial_local_lexical": Path("/private/tmp/spatial"),
                    "agentic_engine": Path("/private/tmp/agentic"),
                    "memory": Path("/private/tmp/memory"),
                    "macos_computer": Path("/private/tmp/computer"),
                },
                result=Path("/private/tmp/result.json"),
            )
        )
        signature = argv.index("--accessibility-review-signature")
        selected = (
            *argv[:signature],
            *argv[signature + 2 :],
            "--chrome-history-row",
            "/private/tmp/chrome-history.json",
            "--expected-chrome-history-row-sha256",
            "sha256:" + ("c" * 64),
        )
        with patch.object(release, "run_web_shell_acceptance") as stable:
            self.assertEqual(release.main(selected), 0)
        actual = stable.call_args.args[0]
        self.assertIsNone(actual.accessibility_review_signature)
        self.assertEqual(actual.chrome_history_row, Path("/private/tmp/chrome-history.json"))
        self.assertEqual(actual.expected_chrome_history_row_sha256, selected[-1])
        with (
            patch("sys.stderr", new_callable=io.StringIO),
            self.assertRaises(SystemExit) as failure,
        ):
            release._build_parser().parse_args(
                (*argv, "--browser-matrix-runner", "/private/tmp/runner")
            )
        self.assertEqual(failure.exception.code, 2)

    def test_main_delegates_the_installed_agentic_engine_suite(self) -> None:
        runtime_pin = "a" * 40
        argv = (
            "agentic-engine-tests",
            "--runtime-pin",
            runtime_pin,
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--openai-provider-repository",
            "/private/tmp/openai",
            "--ollama-provider-repository",
            "/private/tmp/ollama",
            "--artifact-dir",
            "/private/tmp/artifacts",
        )

        with patch.object(release, "run_agentic_engine_test_suite") as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            artifact_directory=Path("/private/tmp/artifacts"),
            openai_provider_repository=Path("/private/tmp/openai"),
            ollama_provider_repository=Path("/private/tmp/ollama"),
        )
        roles = RolePaths(*(Path(f"/private/tmp/role-{index}") for index in range(8)))
        self.assertEqual(
            roles.pinned_roles(
                gate_id="agentic_engine_test_suite",
                working_role="agentic_engine",
                final_gate=False,
            ),
            ("core_runtime", "agentic_engine", "openai_provider", "ollama_provider"),
        )
        self.assertEqual(
            roles.pinned_roles(
                gate_id="macos_computer_test_suite",
                working_role="macos_computer",
                final_gate=False,
            ),
            ("core_runtime", "macos_computer"),
        )

    def test_main_delegates_the_installed_macos_computer_suite(self) -> None:
        runtime_pin = "a" * 40
        argv = (
            "macos-computer-tests",
            "--runtime-pin",
            runtime_pin,
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--artifact-dir",
            "/private/tmp/artifacts",
        )

        with patch.object(release, "run_macos_computer_test_suite") as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            artifact_directory=Path("/private/tmp/artifacts"),
        )

    def test_main_delegates_the_composite_plugin_boundary_suite(self) -> None:
        runtime_pin = "a" * 40
        argv = (
            "plugin-boundary-tests",
            "--runtime-pin",
            runtime_pin,
            "--public-text-link-filter-repository",
            "/private/tmp/public-text-link-filter",
            "--spatial-local-lexical-repository",
            "/private/tmp/spatial-local-lexical",
        )

        with patch.object(release, "run_plugin_boundary_tests") as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            runtime_pin=runtime_pin,
            public_text_link_filter_repository=Path("/private/tmp/public-text-link-filter"),
            spatial_local_lexical_repository=Path("/private/tmp/spatial-local-lexical"),
        )

    def test_parser_exposes_the_closed_offline_install_surfaces(self) -> None:
        parser = release._build_parser()
        runtime_pin = "a" * 40

        dependencies = parser.parse_args(
            (
                "install-dependencies",
                "--runtime-pin",
                runtime_pin,
                "--dependency-wheelhouse",
                "/private/tmp/wheelhouse",
                "--python",
                "/private/tmp/dev/bin/python",
            )
        )
        server = parser.parse_args(
            (
                "install-server",
                "--runtime-pin",
                runtime_pin,
                "--compatibility-lock",
                "/private/tmp/compatibility-lock.json",
                "--dependency-wheelhouse",
                "/private/tmp/wheelhouse",
                "--artifact-dir",
                "/private/tmp/artifacts",
                "--python",
                "/private/tmp/server/bin/python",
            )
        )

        self.assertEqual(dependencies.command, "install-dependencies")
        self.assertEqual(dependencies.python, Path("/private/tmp/dev/bin/python"))
        self.assertEqual(server.command, "install-server")
        self.assertEqual(server.compatibility_lock, Path("/private/tmp/compatibility-lock.json"))
        self.assertEqual(server.artifact_dir, Path("/private/tmp/artifacts"))

    def test_main_delegates_only_the_offline_install_coordinates(self) -> None:
        runtime_pin = "a" * 40
        with (
            patch.object(
                release,
                "install_dependencies",
                return_value=Path("/private/tmp/dev/bin/python"),
            ) as install_dependencies,
            patch.object(
                release,
                "install_server_environment",
                return_value=Path("/private/tmp/server/bin/python"),
            ) as install_server,
        ):
            self.assertEqual(
                release.main(
                    (
                        "install-dependencies",
                        "--runtime-pin",
                        runtime_pin,
                        "--dependency-wheelhouse",
                        "/private/tmp/wheelhouse",
                        "--python",
                        "/private/tmp/dev/bin/python",
                    )
                ),
                0,
            )
            self.assertEqual(
                release.main(
                    (
                        "install-server",
                        "--runtime-pin",
                        runtime_pin,
                        "--compatibility-lock",
                        "/private/tmp/lock.json",
                        "--dependency-wheelhouse",
                        "/private/tmp/wheelhouse",
                        "--artifact-dir",
                        "/private/tmp/artifacts",
                        "--python",
                        "/private/tmp/server/bin/python",
                    )
                ),
                0,
            )

        install_dependencies.assert_called_once_with(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            python=Path("/private/tmp/dev/bin/python"),
        )
        install_server.assert_called_once_with(
            runtime_pin=runtime_pin,
            compatibility_lock=Path("/private/tmp/lock.json"),
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            artifact_directory=Path("/private/tmp/artifacts"),
            python=Path("/private/tmp/server/bin/python"),
        )

    def test_parser_exposes_the_closed_run_gate_surface(self) -> None:
        runtime_pin = "a" * 40
        argv = (
            "run-gate",
            "--runtime-pin",
            runtime_pin,
            "--gate",
            "core_non_live_test_suite",
            "--compatibility-lock",
            "/private/tmp/compatibility-lock.json",
            "--evidence-dir",
            "/private/tmp/evidence",
            "--diagnostic-dir",
            "/private/tmp/diagnostics",
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--runtime-python",
            "/private/tmp/runtime/bin/python",
            "--external-python",
            "/private/tmp/runtime/bin/python",
            "--ollama-provider-repository",
            "/private/tmp/ollama",
            "--openai-provider-repository",
            "/private/tmp/openai",
            "--public-text-link-filter-repository",
            "/private/tmp/public-text-link-filter",
            "--spatial-local-lexical-repository",
            "/private/tmp/spatial-local-lexical",
            "--agentic-engine-repository",
            "/private/tmp/engine",
            "--memory-repository",
            "/private/tmp/memory",
            "--macos-computer-repository",
            "/private/tmp/computer",
            "--artifact-dir",
            "/private/tmp/artifacts",
            "--verified-rebuild-dir",
            "/private/tmp/rebuild",
        )
        parser = release._build_parser()
        args = parser.parse_args(argv)

        self.assertEqual(args.command, "run-gate")
        self.assertEqual(args.runtime_pin, runtime_pin)
        self.assertEqual(args.gate, "core_non_live_test_suite")
        self.assertEqual(args.diagnostic_dir, Path("/private/tmp/diagnostics"))
        self.assertEqual(args.dependency_wheelhouse, Path("/private/tmp/wheelhouse"))
        self.assertEqual(args.artifact_dir, Path("/private/tmp/artifacts"))
        self.assertEqual(args.verified_rebuild_dir, Path("/private/tmp/rebuild"))

        diagnostic_index = argv.index("--diagnostic-dir")
        without_diagnostics = argv[:diagnostic_index] + argv[diagnostic_index + 2 :]
        with (
            patch("sys.stderr", new_callable=io.StringIO),
            self.assertRaises(SystemExit) as failure,
        ):
            parser.parse_args(without_diagnostics)
        self.assertEqual(failure.exception.code, 2)

    def test_main_delegates_only_the_parsed_run_gate_coordinates(self) -> None:
        output = Path("/private/tmp/evidence/core_non_live_test_suite.json")
        argv = (
            "run-gate",
            "--runtime-pin",
            "a" * 40,
            "--gate",
            "core_non_live_test_suite",
            "--compatibility-lock",
            "/private/tmp/lock.json",
            "--evidence-dir",
            "/private/tmp/evidence",
            "--diagnostic-dir",
            "/private/tmp/diagnostics",
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--runtime-python",
            "/private/tmp/python",
            "--external-python",
            "/private/tmp/python",
            "--ollama-provider-repository",
            "/private/tmp/ollama",
            "--openai-provider-repository",
            "/private/tmp/openai",
            "--public-text-link-filter-repository",
            "/private/tmp/public-text-link-filter",
            "--spatial-local-lexical-repository",
            "/private/tmp/spatial-local-lexical",
            "--agentic-engine-repository",
            "/private/tmp/engine",
            "--memory-repository",
            "/private/tmp/memory",
            "--macos-computer-repository",
            "/private/tmp/computer",
        )

        with patch.object(release, "run_direct_acceptance_gate", return_value=output) as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            gate_id="core_non_live_test_suite",
            compatibility_lock=Path("/private/tmp/lock.json"),
            evidence_directory=Path("/private/tmp/evidence"),
            diagnostic_directory=Path("/private/tmp/diagnostics"),
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            runtime_pin="a" * 40,
            runtime_python=Path("/private/tmp/python"),
            external_python=Path("/private/tmp/python"),
            ollama_provider_repository=Path("/private/tmp/ollama"),
            openai_provider_repository=Path("/private/tmp/openai"),
            public_text_link_filter_repository=Path("/private/tmp/public-text-link-filter"),
            spatial_local_lexical_repository=Path("/private/tmp/spatial-local-lexical"),
            agentic_engine_repository=Path("/private/tmp/engine"),
            memory_repository=Path("/private/tmp/memory"),
            macos_computer_repository=Path("/private/tmp/computer"),
            artifact_directory=None,
            verified_rebuild_directory=None,
            web_shell_archive=None,
            web_shell_compatibility=None,
            expected_web_shell_compatibility_sha256=None,
            node_executable=None,
            npm_cli=None,
            npm_cache=None,
            web_shell_integration_contract=None,
            accessibility_review=None,
            accessibility_review_signature=None,
            chrome_history_row=None,
            expected_chrome_history_row_sha256=None,
            rollback_record=None,
        )


if __name__ == "__main__":
    unittest.main()
