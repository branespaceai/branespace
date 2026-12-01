"""Shell-free exact Core non-live release test orchestration."""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from tools.release_support.build import run_command
from tools.release_support.environment import qualified_dev_environment
from tools.release_support.external_tests import qualified_artifact_dev_environment
from tools.release_support.identity import CORE_VERSION, REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs

_TEST_CHILD_FIXED_ENVIRONMENT = {
    "LANG": "C",
    "LC_ALL": "C",
    "PATH": "/usr/bin:/bin",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
    "PYTHONNOUSERSITE": "1",
    "RUFF_NO_CACHE": "1",
}
_TEST_CHILD_PRIVATE_PATHS = {
    "TMPDIR": "tmp",
    "XDG_CACHE_HOME": ".cache",
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
}
_TEST_CHILD_UMASK = 0o022
INVENTORY_PHASE_TIMEOUT_SECONDS = 900
FAST_PHASE_TIMEOUT_SECONDS = 1_800
EXTENDED_PHASE_TIMEOUT_SECONDS = 18_000
_FIRST_STABLE_FAST_EXTRA_SECONDS = 900
AGGREGATE_ENVELOPE_SECONDS = 900
CORE_NON_LIVE_GATE_TIMEOUT_SECONDS = (
    INVENTORY_PHASE_TIMEOUT_SECONDS
    + FAST_PHASE_TIMEOUT_SECONDS
    + EXTENDED_PHASE_TIMEOUT_SECONDS
    + AGGREGATE_ENVELOPE_SECONDS
)
_INVENTORY = ("inventory", ("validate",), INVENTORY_PHASE_TIMEOUT_SECONDS)
_FAST_ARGUMENTS = ("run", "fast", "-v", "--parallel")
_PHASES_BY_SCOPE = {
    "full": (
        _INVENTORY,
        ("fast", _FAST_ARGUMENTS, FAST_PHASE_TIMEOUT_SECONDS),
        ("extended", ("run", "extended", "-v", "--parallel"), EXTENDED_PHASE_TIMEOUT_SECONDS),
    ),
    "first-stable-blocking": (
        _INVENTORY,
        ("fast", _FAST_ARGUMENTS, FAST_PHASE_TIMEOUT_SECONDS + _FIRST_STABLE_FAST_EXTRA_SECONDS),
        (
            "first-stable-focused",
            ("first-stable-focused", "-v", "--parallel"),
            EXTENDED_PHASE_TIMEOUT_SECONDS - _FIRST_STABLE_FAST_EXTRA_SECONDS,
        ),
    ),
    "first-stable-remaining": (
        (
            "first-stable-remaining",
            ("first-stable-remaining", "-v", "--parallel"),
            EXTENDED_PHASE_TIMEOUT_SECONDS,
        ),
    ),
}
NON_LIVE_SCOPES = tuple(_PHASES_BY_SCOPE)


def run_non_live_release_tests(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    scope: str = "full",
) -> None:
    """Run the selected, fixed test phases in an exact installed Core environment."""

    if scope not in _PHASES_BY_SCOPE:
        raise ReleaseValidationError("unknown Core non-live test scope")
    if scope != "full" and CORE_VERSION != "0.1.0":
        raise ReleaseValidationError("first-stable test scopes require release 0.1.0")
    validate_release_inputs(runtime_pin=runtime_pin)
    with (
        qualified_dev_environment(dependency_wheelhouse) as qualified,
        tempfile.TemporaryDirectory(prefix="branespace-core-non-live-tests-") as temporary,
        qualified_artifact_dev_environment(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=dependency_wheelhouse,
            artifact_directory=artifact_directory,
            root=Path(temporary).resolve(),
            qualified=qualified,
        ) as installed,
    ):
        child_environment = _test_child_environment(qualified.environment)
        for phase, arguments, timeout_seconds in _PHASES_BY_SCOPE[scope]:
            qualified.require_current()
            installed.require_current()
            print(
                "branespace-release-phase-v1 "
                f"phase={phase} state=start timeout_seconds={timeout_seconds}",
                file=sys.stderr,
                flush=True,
            )
            try:
                run_command(
                    (str(installed.python), "-B", "tools/repository/test_tiers.py", *arguments),
                    cwd=REPOSITORY_ROOT,
                    environment=child_environment,
                    child_umask=_TEST_CHILD_UMASK,
                    timeout_seconds=timeout_seconds,
                    stream_output=True,
                )
            except BaseException as exc:
                print(
                    "branespace-release-phase-v1 "
                    f"phase={phase} state=failed "
                    f"classification={_phase_failure_classification(exc)}",
                    file=sys.stderr,
                    flush=True,
                )
                raise
            print(
                f"branespace-release-phase-v1 phase={phase} state=passed",
                file=sys.stderr,
                flush=True,
            )
            installed.require_current()
            qualified.require_current()
    validate_release_inputs(runtime_pin=runtime_pin)


def _test_child_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Remove release authority controls at the explicit test-child boundary."""

    if any(environment.get(key) != value for key, value in _TEST_CHILD_FIXED_ENVIRONMENT.items()):
        raise ReleaseValidationError("qualified test environment has invalid fixed values")
    home_value = environment.get("HOME")
    if not isinstance(home_value, str) or not home_value:
        raise ReleaseValidationError("qualified test environment has no private home")
    home = Path(home_value)
    if not home.is_absolute() or home != home.resolve(strict=False):
        raise ReleaseValidationError("qualified test environment home is not canonical")
    private_paths = {
        key: str(home / relative) for key, relative in _TEST_CHILD_PRIVATE_PATHS.items()
    }
    if any(environment.get(key) != value for key, value in private_paths.items()):
        raise ReleaseValidationError("qualified test environment has invalid private paths")
    return {
        "HOME": home_value,
        **_TEST_CHILD_FIXED_ENVIRONMENT,
        **private_paths,
    }


def _phase_failure_classification(exc: BaseException) -> str:
    if not isinstance(exc, ReleaseValidationError):
        return "interrupted"
    message = str(exc)
    if message == "release build command timed out":
        return "timeout"
    if message.startswith("command failed with "):
        return "nonzero"
    if message.endswith(" exceeded its bound"):
        return "output_limit"
    if message.endswith(" left a descendant process"):
        return "custody"
    return "runner"
