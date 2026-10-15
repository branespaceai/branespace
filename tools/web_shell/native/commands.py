"""Bounded desktop preparation commands with private retained diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result


def run_step(
    command: list[str],
    *,
    workspace: Path,
    label: str,
    timeout: float = 180,
    user_keychain: bool = False,
) -> bytes:
    """Bound execution and retain private diagnostics, including failed steps."""
    if user_keychain and command[0] != "/usr/bin/codesign":
        raise ReleaseValidationError("only native signing may use the operator's Keychain home")
    state = workspace / "progress.json"
    state.write_text(json.dumps({"phase": label, "state": "running"}) + "\n")
    state.chmod(0o600)
    try:
        result = run_captured_process_result(
            command,
            cwd=workspace,
            environment={
                # Runtime probes remain isolated; codesign needs the existing
                # user's Keychain search list, without inheriting other variables.
                "HOME": str(Path.home() if user_keychain else workspace),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "C",
            },
            timeout_seconds=timeout,
            label=label,
            maximum_stdout_bytes=1024 * 1024,
            maximum_stderr_bytes=1024 * 1024,
            child_umask=0o077,
        )
        log = workspace / (label + ".log")
        log.write_bytes(result.stdout + result.stderr)
        log.chmod(0o600)
        if result.returncode:
            raise ReleaseValidationError(f"{label} failed; see the private preparation log")
    except BaseException:
        state.write_text(json.dumps({"phase": label, "state": "failed"}) + "\n")
        raise
    state.write_text(json.dumps({"phase": label, "state": "passed"}) + "\n")
    return result.stdout
