from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import release


class ReleaseGateCliTests(unittest.TestCase):
    def test_main_delegates_the_installed_agentic_engine_suite(self) -> None:
        runtime_pin = "a" * 40
        argv = (
            "agentic-engine-tests",
            "--runtime-pin",
            runtime_pin,
            "--dependency-wheelhouse",
            "/private/tmp/wheelhouse",
            "--artifact-dir",
            "/private/tmp/artifacts",
        )

        with patch.object(release, "run_agentic_engine_test_suite") as run:
            self.assertEqual(release.main(argv), 0)

        run.assert_called_once_with(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            artifact_directory=Path("/private/tmp/artifacts"),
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
            agentic_engine_repository=Path("/private/tmp/engine"),
            memory_repository=Path("/private/tmp/memory"),
            macos_computer_repository=Path("/private/tmp/computer"),
            artifact_directory=None,
            verified_rebuild_directory=None,
        )


if __name__ == "__main__":
    unittest.main()
