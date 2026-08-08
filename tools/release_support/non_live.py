"""Shell-free exact Core non-live release test orchestration."""

from __future__ import annotations

from pathlib import Path

from tools.release_support.build import run_command
from tools.release_support.environment import qualified_dev_environment
from tools.release_support.identity import REPOSITORY_ROOT
from tools.release_support.inputs import validate_release_inputs


def run_non_live_release_tests(*, runtime_pin: str, dependency_wheelhouse: Path) -> None:
    """Validate inventory, then run exact fast and extended lanes in order."""

    validate_release_inputs(runtime_pin=runtime_pin)
    with qualified_dev_environment(dependency_wheelhouse) as qualified:
        for arguments in (
            ("validate",),
            ("run", "fast", "-v"),
            ("run", "extended", "-v"),
        ):
            qualified.require_current()
            run_command(
                (str(qualified.python), "-B", "tools/test_tiers.py", *arguments),
                cwd=REPOSITORY_ROOT,
                environment=qualified.environment,
            )
            qualified.require_current()
    validate_release_inputs(runtime_pin=runtime_pin)
