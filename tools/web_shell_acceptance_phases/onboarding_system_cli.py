"""Bounded installed-CLI concurrency actors for System CAS qualification."""

from __future__ import annotations

import os
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.contracts import AcceptanceContext
from tools.web_shell_acceptance_phases.runtime import InstalledWebShellWorkspace

CLI_TIMEOUT_SECONDS = 20.0
MAX_CLI_OUTPUT_BYTES = 64 * 1024


def advance_settings_revision(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    *,
    plugin_id: str,
    expected_revision: str | None,
) -> None:
    arguments = [
        "plugin-settings",
        "replace",
        plugin_id,
        "--home",
        str(workspace.home),
        "--plugin-source-root",
        str(workspace.catalog_root),
        "--settings-json-stdin",
    ]
    if expected_revision is None:
        arguments.append("--expect-absent")
    else:
        arguments.extend(("--expected-revision", expected_revision))
    _run_installed_cli(context, workspace, arguments, stdin=b"{}")


def advance_registry_revision(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    *,
    source_id: str,
    expected_revision: str,
) -> None:
    _run_installed_cli(
        context,
        workspace,
        [
            "plugin-registries",
            "replace",
            source_id,
            "--home",
            str(workspace.home),
            "--expected-revision",
            expected_revision,
            "--display-name",
            "Acceptance registry externally advanced",
            "--priority",
            "0",
            "--enabled",
        ],
        stdin=b"",
    )


def _run_installed_cli(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    arguments: list[str],
    *,
    stdin: bytes,
) -> None:
    python = context.installed_python
    if python is None:
        raise WebShellAcceptanceError("installed CLI concurrency actor is unavailable")
    workspace.require_current()
    try:
        result = run_captured_process_result(
            (str(python), "-I", "-B", "-m", "branespace", *arguments),
            cwd=Path("/"),
            environment=_closed_environment(workspace),
            timeout_seconds=CLI_TIMEOUT_SECONDS,
            label="installed CLI concurrency actor",
            maximum_stdout_bytes=MAX_CLI_OUTPUT_BYTES,
            maximum_stderr_bytes=MAX_CLI_OUTPUT_BYTES,
            input_bytes=stdin,
            child_umask=0o077,
        )
    except ReleaseValidationError as exc:
        raise WebShellAcceptanceError("installed CLI concurrency actor failed") from exc
    if result.returncode != 0:
        raise WebShellAcceptanceError("installed CLI concurrency actor failed")
    workspace.require_current()


def _closed_environment(workspace: InstalledWebShellWorkspace) -> dict[str, str]:
    environment = {
        "HOME": str(workspace.root),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(workspace.root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


__all__ = ("advance_registry_revision", "advance_settings_revision")
