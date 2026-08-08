"""Shell-free exact Core non-live release test orchestration."""

from __future__ import annotations

import tempfile
from pathlib import Path

from tools.release_support.build import run_command
from tools.release_support.environment import qualified_dev_environment
from tools.release_support.external_tests import qualified_artifact_dev_environment
from tools.release_support.identity import REPOSITORY_ROOT
from tools.release_support.inputs import validate_release_inputs


def run_non_live_release_tests(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
) -> None:
    """Validate inventory, then run exact fast and extended lanes in order."""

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
        for arguments in (
            ("validate",),
            ("run", "fast", "-v"),
            ("run", "extended", "-v"),
        ):
            qualified.require_current()
            installed.require_current()
            run_command(
                (str(installed.python), "-B", "tools/test_tiers.py", *arguments),
                cwd=REPOSITORY_ROOT,
                environment=qualified.environment,
            )
            installed.require_current()
            qualified.require_current()
    validate_release_inputs(runtime_pin=runtime_pin)
