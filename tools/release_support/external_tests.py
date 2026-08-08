"""Qualified external suites that require an installed Core runtime."""

from __future__ import annotations

import stat
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from tools.release_dependency_install import (
    QualifiedExternalTestEnvironment,
    qualified_external_test_environment,
)
from tools.release_support.build import run_command
from tools.release_support.environment import (
    QualifiedDevEnvironment,
    qualified_dev_environment,
)
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs
from tools.release_support.smoke import _create_without_pip_environment

_AGENTIC_ENGINE_CORE_INTEGRATION_TESTS = (
    "test_agentic_engine_plugin.AgenticEngineDeploymentTests."
    "test_install_enable_activate_and_runtime_loading_registers_both_providers",
    "test_sequential_runtime_provider.CoreSequentialWorkerExecutionProofTests."
    "test_exact_strategy_bytes_complete_one_real_ipc_model_move",
    "test_sequential_runtime_provider.CoreSequentialWorkerExecutionProofTests."
    "test_exact_source_completes_real_computer_model_computer_moves",
    "test_sequential_runtime_provider.CoreSequentialWorkerExecutionProofTests."
    "test_exact_source_rejects_insufficient_computer_allowance_without_moves",
)
_MACOS_CORE_INTEGRATION_TESTS = (
    "test_macos_provider_core_integration.MacOSProviderCoreIntegrationTests."
    "test_real_core_mount_executes_through_exact_supervised_facet",
    "test_macos_provider_core_integration.MacOSProviderCoreIntegrationTests."
    "test_real_mounted_execution_dies_with_supervisor_parent",
)


@contextmanager
def qualified_artifact_dev_environment(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    root: Path,
    qualified: QualifiedDevEnvironment,
) -> Iterator[QualifiedExternalTestEnvironment]:
    """Yield one fresh dev-lock environment with exact noneditable Core."""

    environment = root / "artifact-dev-venv"
    _create_without_pip_environment(
        environment,
        cwd=root,
        qualified=qualified,
    )
    expected_python = environment / "bin/python"
    try:
        with qualified_external_test_environment(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=dependency_wheelhouse,
            artifact_directory=artifact_directory,
            python=expected_python,
        ) as installed:
            if installed.python != expected_python:
                raise ReleaseValidationError(
                    "artifact development environment returned a foreign Python"
                )
            qualified.require_current()
            yield installed
    except BaseException as primary:
        try:
            qualified.require_current()
        except BaseException as secondary:
            primary.add_note(
                "final release environment validation also failed: "
                f"{type(secondary).__name__}: {secondary}"
            )
        raise
    else:
        qualified.require_current()


def run_agentic_engine_test_suite(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
) -> None:
    """Run the exact Agentic Engine suite with an R-artifact-installed Core."""

    _run_installed_core_external_suite(
        runtime_pin=runtime_pin,
        dependency_wheelhouse=dependency_wheelhouse,
        artifact_directory=artifact_directory,
        repository_label="Agentic Engine",
        exact_integration_tests=_AGENTIC_ENGINE_CORE_INTEGRATION_TESTS,
    )


def run_macos_computer_test_suite(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
) -> None:
    """Run the exact macOS provider suite with an R-artifact-installed Core."""

    _run_installed_core_external_suite(
        runtime_pin=runtime_pin,
        dependency_wheelhouse=dependency_wheelhouse,
        artifact_directory=artifact_directory,
        repository_label="macOS computer",
        exact_integration_tests=_MACOS_CORE_INTEGRATION_TESTS,
    )


def _run_installed_core_external_suite(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    repository_label: str,
    exact_integration_tests: tuple[str, ...],
) -> None:
    validate_release_inputs(runtime_pin=runtime_pin)
    repository = _canonical_external_repository(Path.cwd(), label=repository_label)
    with qualified_dev_environment(dependency_wheelhouse) as qualified:
        qualified.require_current()
        with tempfile.TemporaryDirectory(
            prefix=f"branespace-{repository_label.lower().replace(' ', '-')}-suite-"
        ) as temporary:
            root = Path(temporary).resolve()
            with qualified_artifact_dev_environment(
                runtime_pin=runtime_pin,
                dependency_wheelhouse=dependency_wheelhouse,
                artifact_directory=artifact_directory,
                root=root,
                qualified=qualified,
            ) as installed:
                child_environment = _external_suite_environment(qualified)
                commands = (
                    (
                        str(installed.python),
                        "-B",
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        "tests",
                        "-v",
                    ),
                    (
                        str(installed.python),
                        "-B",
                        "-c",
                        _zero_skip_runner(len(exact_integration_tests)),
                        *exact_integration_tests,
                    ),
                )
                for arguments in commands:
                    qualified.require_current()
                    installed.require_current()
                    run_command(
                        arguments,
                        cwd=repository,
                        environment=child_environment,
                    )
                    installed.require_current()
                    qualified.require_current()
    validate_release_inputs(runtime_pin=runtime_pin)


def _zero_skip_runner(expected_tests: int) -> str:
    return (
        "import importlib.machinery,pathlib,sys,types,unittest;"
        "root=pathlib.Path.cwd().resolve();"
        "test_root=(root/'tests').resolve(strict=True);"
        "package=types.ModuleType('tests');"
        "package.__path__=[str(test_root)];"
        "package.__package__='tests';"
        "package.__spec__=importlib.machinery.ModuleSpec('tests',None,is_package=True);"
        "sys.modules['tests']=package;"
        "sys.path.insert(0,str(test_root));"
        "loader=unittest.TestLoader();"
        "suite=loader.loadTestsFromNames(sys.argv[1:]);"
        "result=unittest.TextTestRunner(verbosity=2).run(suite);"
        "raise SystemExit(0 if result.wasSuccessful() and "
        f"result.testsRun=={expected_tests} and not result.skipped and "
        "not result.expectedFailures and not result.unexpectedSuccesses else 1)"
    )


def _external_suite_environment(
    qualified: QualifiedDevEnvironment,
) -> Mapping[str, str]:
    environment = dict(qualified.environment)
    core_runtime = str(REPOSITORY_ROOT.resolve(strict=True))
    environment["BRANESPACE_CORE_ROOT"] = core_runtime
    environment["BRANESPACE_REPO"] = core_runtime
    return environment


def _canonical_external_repository(path: Path, *, label: str) -> Path:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
        git_status = (resolved / ".git").lstat()
        tests_status = (resolved / "tests").lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} suite repository is unavailable") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISDIR(status.st_mode)
        or path != resolved
        or stat.S_ISLNK(git_status.st_mode)
        or not stat.S_ISDIR(git_status.st_mode)
        or stat.S_ISLNK(tests_status.st_mode)
        or not stat.S_ISDIR(tests_status.st_mode)
        or resolved == REPOSITORY_ROOT.resolve(strict=True)
    ):
        raise ReleaseValidationError(f"{label} suite repository is not canonical")
    return resolved


__all__ = [
    "qualified_artifact_dev_environment",
    "run_agentic_engine_test_suite",
    "run_macos_computer_test_suite",
]
