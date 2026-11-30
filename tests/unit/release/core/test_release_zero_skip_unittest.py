from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
import venv
from dataclasses import dataclass
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_SOURCE_PATH,
    load_acceptance_procedures,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import render_command
from tools.repository.repository_paths import REPOSITORY_ROOT

RUNNER_SOURCE = REPOSITORY_ROOT / "tools" / "core_release" / "release_zero_skip_unittest.py"
PIN = "a" * 40


class ReleaseZeroSkipUnittestTests(unittest.TestCase):
    def test_exact_runner_uses_installed_core_without_source_shadowing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _runner_fixture(Path(temporary).resolve())

            completed = fixture.run(
                "--expected-tests",
                "1",
                "tests.test_exact.ExactTests.test_installed_origin",
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Ran 1 test", completed.stderr)

    def test_skip_expected_failure_unexpected_success_and_wrong_count_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _runner_fixture(Path(temporary).resolve())
            cases = (
                ("test_skipped", "1", "skips=1"),
                ("test_expected_failure", "1", "expected_failures=1"),
                ("test_unexpected_success", "1", "unexpected_successes=1"),
                ("test_installed_origin", "2", "tests_run=1, expected_tests=2"),
            )

            for method, expected_tests, diagnostic in cases:
                with self.subTest(method=method):
                    completed = fixture.run(
                        "--expected-tests",
                        expected_tests,
                        f"tests.test_exact.ExactTests.{method}",
                    )
                    self.assertEqual(completed.returncode, 1, completed.stderr)
                    self.assertIn(diagnostic, completed.stderr)

    def test_runner_rejects_installed_core_inside_pinned_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _runner_fixture(
                Path(temporary).resolve(),
                environment_inside_core=True,
            )

            completed = fixture.run(
                "--expected-tests",
                "1",
                "tests.test_exact.ExactTests.test_installed_origin",
            )

        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("resolved from the pinned source checkout", completed.stderr)

    def test_runner_rejects_core_outside_authenticated_environment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _runner_fixture(
                Path(temporary).resolve(),
                foreign_core_outside_environment=True,
            )

            completed = fixture.run(
                "--expected-tests",
                "1",
                "tests.test_exact.ExactTests.test_installed_origin",
            )

        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("outside the authenticated Python environment", completed.stderr)


class DirectGateCoordinatesTests(unittest.TestCase):
    def test_current_plugin_migration_gate_resolves_each_test_target(self) -> None:
        registry = load_acceptance_procedures(REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH)
        command = registry["procedures"]["plugin_migration_matrix"]["command_template"].split()
        targets = command[command.index("unittest") + 1 : -1]
        self.assertTrue(targets)
        loader = unittest.TestLoader()
        for target in targets:
            with self.subTest(target=target):
                self.assertGreater(loader.loadTestsFromName(target).countTestCases(), 0)
        self.assertEqual(loader.errors, [])

    def test_zero_skip_runner_has_one_exact_isolated_command_shape(self) -> None:
        placeholders = {
            "installed_python": "/qualified/installed-python",
            "core_runtime": "/qualified/core",
        }
        command = (
            "{installed_python} -I -B tools/core_release/release_zero_skip_unittest.py "
            "--expected-tests 1 "
            "tests.example.ExactTests.test_exact"
        )

        arguments = render_command(
            command,
            placeholders=placeholders,
            expected_python=Path("/qualified/installed-python"),
        )

        self.assertEqual(
            arguments[:8],
            (
                "/qualified/installed-python",
                "-I",
                "-B",
                "tools/core_release/release_zero_skip_unittest.py",
                "--expected-tests",
                "1",
                "tests.example.ExactTests.test_exact",
            ),
        )
        mutations = (
            command.replace("-I -B", "-B", 1),
            command.replace("-I -B", "-I -S -B", 1),
            command.replace("--expected-tests 1", "--expected-tests 0", 1),
            command.replace("tests.example", "example", 1),
            command.replace(
                "tools/core_release/release_zero_skip_unittest.py",
                "/qualified/other/tools/core_release/release_zero_skip_unittest.py",
                1,
            ),
        )
        for mutated in mutations:
            with (
                self.subTest(command=mutated),
                self.assertRaisesRegex(ReleaseValidationError, "zero-skip"),
            ):
                render_command(
                    mutated,
                    placeholders=placeholders,
                    expected_python=Path("/qualified/installed-python"),
                )

    def test_all_48_registry_templates_include_39_exact_direct_gates(self) -> None:
        registry_path = Path("docs/release/qualification/0.1.0rc1-acceptance-procedures.json")
        procedures = load_acceptance_procedures(registry_path)["procedures"]
        values = {
            "runtime_python": "/qualified/python",
            "external_python": "/qualified/python",
            "installed_python": "/qualified/installed-python",
            "runtime_pin": PIN,
            "compatibility_lock": "/qualified/compatibility-lock.json",
            "dependency_wheelhouse": "/qualified/wheelhouse",
            "artifact_directory": "/qualified/artifacts",
            "verified_rebuild_directory": "/qualified/rebuild",
            "evidence_directory": "/qualified/evidence",
            "diagnostic_directory": "/qualified/diagnostics/web-shell",
            "core_runtime": "/qualified/core",
            "release_tool": "/qualified/core/tools/core_release/release.py",
            "ollama_provider_repository": "/qualified/ollama",
            "openai_provider_repository": "/qualified/openai",
            "public_text_link_filter_repository": "/qualified/public-text-link-filter",
            "spatial_local_lexical_repository": "/qualified/spatial-local-lexical",
            "agentic_engine_repository": "/qualified/agentic",
            "memory_repository": "/qualified/memory",
            "macos_computer_repository": "/qualified/computer",
            "core_wheel": "/qualified/artifacts/branespace.whl",
            "web_shell_archive": "/qualified/web-shell.tar.gz",
            "web_shell_compatibility": "/qualified/web-shell-compatibility.json",
            "expected_web_shell_compatibility_sha256": "sha256:" + ("a" * 64),
            "node_executable": "/qualified/node",
            "npm_cli": "/qualified/npm-cli.js",
            "npm_cache": "/qualified/npm-cache",
            "web_shell_integration_contract": "/qualified/integration-v2.md",
            "accessibility_review": "/qualified/accessibility-review.json",
            "accessibility_review_signature": "/qualified/accessibility-review.sig",
            "rollback_record": "/qualified/rollback.json",
            "web_shell_result": "/qualified/result.json",
        }
        self.assertEqual(len(procedures), 48)
        provider_roles = {
            "memory_test_suite": "memory",
            "ollama_provider_test_suite": "ollama_provider",
            "openai_provider_test_suite": "openai_provider",
        }
        direct_gate_ids: set[str] = set()
        for gate_id, procedure in procedures.items():
            if (
                procedure["details_kind"] not in {"generic", "web_shell"}
                or procedure["evidence_source"] != "direct"
            ):
                continue
            direct_gate_ids.add(gate_id)
            python_key = procedure["command_template"].split(" ", 1)[0][1:-1]
            arguments = render_command(
                procedure["command_template"],
                placeholders=values,
                expected_python=Path(str(values[python_key])),
            )
            self.assertEqual(arguments[0], values[python_key], gate_id)
            if any(argument.endswith("tools/core_release/release.py") for argument in arguments):
                self.assertEqual(arguments[1:4], ("-I", "-S", "-B"), gate_id)
            elif gate_id in provider_roles:
                self.assertEqual(
                    arguments,
                    (
                        "/qualified/installed-python",
                        "-I",
                        "-B",
                        "scripts/verify.py",
                        "--installed-core",
                    ),
                    gate_id,
                )
                self.assertEqual(
                    procedure["working_directory_role"],
                    provider_roles[gate_id],
                    gate_id,
                )
            elif any(
                argument.endswith("tools/core_release/release_zero_skip_unittest.py")
                for argument in arguments
            ):
                self.assertEqual(arguments[1:3], ("-I", "-B"), gate_id)
            else:
                self.assertEqual(arguments[1], "-B", gate_id)
            self.assertIs(type(procedure["timeout_seconds"]), int)
            self.assertGreaterEqual(procedure["timeout_seconds"], 1)
        self.assertEqual(len(direct_gate_ids), 39)
        self.assertEqual(
            procedures["web_shell_presenter_contract"]["timeout_seconds"],
            4800,
        )
        self.assertIn("pre_closeout_clean_source_worktrees", direct_gate_ids)


@dataclass(frozen=True, slots=True)
class _RunnerFixture:
    core_runtime: Path
    runner: Path
    python: Path

    def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (
                str(self.python),
                "-I",
                "-B",
                str(self.runner.relative_to(self.core_runtime)),
                *arguments,
            ),
            cwd=self.core_runtime,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )


def _runner_fixture(
    root: Path,
    *,
    environment_inside_core: bool = False,
    foreign_core_outside_environment: bool = False,
) -> _RunnerFixture:
    core_runtime = root / "core"
    tools = core_runtime / "tools" / "core_release"
    tests = core_runtime / "tests"
    source_package = core_runtime / "branespace"
    tools.mkdir(parents=True)
    tests.mkdir()
    source_package.mkdir()
    runner = tools / RUNNER_SOURCE.name
    shutil.copyfile(RUNNER_SOURCE, runner)
    source_package.joinpath("__init__.py").write_text(
        "raise AssertionError('pinned source Core was imported')\n",
        encoding="utf-8",
    )
    tests.joinpath("test_exact.py").write_text(
        "import pathlib\n"
        "import unittest\n"
        "import branespace\n"
        "class ExactTests(unittest.TestCase):\n"
        "    def test_installed_origin(self):\n"
        "        self.assertIn('artifact-env', pathlib.Path(branespace.__file__).parts)\n"
        "    @unittest.skip('release skips are forbidden')\n"
        "    def test_skipped(self):\n"
        "        pass\n"
        "    @unittest.expectedFailure\n"
        "    def test_expected_failure(self):\n"
        "        self.fail('expected failures are forbidden')\n"
        "    @unittest.expectedFailure\n"
        "    def test_unexpected_success(self):\n"
        "        pass\n",
        encoding="utf-8",
    )
    environment = (
        core_runtime / "artifact-env" if environment_inside_core else root / "artifact-env"
    )
    venv.EnvBuilder(with_pip=False).create(environment)
    python = environment / ("Scripts/python.exe" if _is_windows_venv(environment) else "bin/python")
    purelib = subprocess.run(
        (
            str(python),
            "-I",
            "-B",
            "-c",
            "import sysconfig; print(sysconfig.get_paths()['purelib'])",
        ),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    package_root = Path(purelib)
    if foreign_core_outside_environment:
        package_root = root / "foreign-site"
        package_root.mkdir()
        Path(purelib).joinpath("foreign-core.pth").write_text(
            f"{package_root}\n",
            encoding="utf-8",
        )
    installed_package = package_root / "branespace"
    installed_package.mkdir()
    installed_package.joinpath("__init__.py").write_text(
        "ARTIFACT_ISOLATED = True\n",
        encoding="utf-8",
    )
    return _RunnerFixture(core_runtime.resolve(), runner.resolve(), python.resolve())


def _is_windows_venv(environment: Path) -> bool:
    return (environment / "Scripts").is_dir()


if __name__ == "__main__":
    unittest.main()
