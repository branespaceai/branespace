"""Exact offline npm installation and build primitives for Web Shell qualification."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_process_with_logged_output
from tools.release_gate_runner.execution import run_captured_process
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    canonical_existing_path,
    capture_regular_file,
)

INSTALL_TIMEOUT_SECONDS = 300
BUILD_STEP_TIMEOUT_SECONDS = 180


class WebShellOfflineNpmError(ReleaseValidationError):
    """One fixed offline npm operation failed closed."""


def install_locked_dependencies(
    *,
    node_executable: Path,
    npm_cli: Path,
    npm_cache: Path,
    web_root: Path,
    private_home: Path,
    log_directory: Path | None = None,
) -> Path:
    """Materialize one absent node_modules from the captured lock and SRI cache."""

    node = _regular_executable(node_executable, label="Node executable")
    npm = _regular_file(npm_cli, label="npm CLI")
    cache = _directory(npm_cache, label="npm cache")
    root = _directory(web_root, label="Web Shell build root")
    home = _directory(private_home, label="offline npm private home")
    source = _source_snapshot(root)
    node_modules = root / "node_modules"
    if node_modules.exists() or node_modules.is_symlink():
        raise WebShellOfflineNpmError("offline npm node_modules target was reused")
    temporary = home / "tmp"
    temporary.mkdir(mode=0o700)
    environment = closed_npm_environment(home=home, temporary=temporary)
    _run(
        (
            str(node),
            str(npm),
            "ci",
            "--cache",
            str(cache),
            "--offline",
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
        ),
        cwd=root,
        environment=environment,
        timeout_seconds=INSTALL_TIMEOUT_SECONDS,
        label="Web Shell exact offline npm installation",
        log_path=log_directory / "offline-npm.log" if log_directory is not None else None,
    )
    if _source_snapshot(root) != source:
        raise WebShellOfflineNpmError("offline npm changed Web Shell package inputs")
    return _directory(node_modules, label="materialized Web Shell node_modules")


def run_locked_build(
    *,
    node_executable: Path,
    web_root: Path,
    private_home: Path,
    source_date_epoch: int,
    log_directory: Path | None = None,
) -> Path:
    """Run the fixed TypeScript check and Vite build against installed dependencies."""

    node = _regular_executable(node_executable, label="Node executable")
    root = _directory(web_root, label="Web Shell build root")
    home = _directory(private_home, label="offline npm private home")
    node_modules = _directory(root / "node_modules", label="Web Shell node_modules")
    source = _source_snapshot(root)
    if type(source_date_epoch) is not int or not 0 <= source_date_epoch <= 253402300799:
        raise WebShellOfflineNpmError("Web Shell SOURCE_DATE_EPOCH is invalid")
    temporary = home / "tmp"
    if not temporary.exists():
        temporary.mkdir(mode=0o700)
    environment = {
        **closed_npm_environment(home=home, temporary=temporary),
        "SOURCE_DATE_EPOCH": str(source_date_epoch),
        "TZ": "UTC",
    }
    steps = (
        ("typescript", node_modules / "typescript/bin/tsc", ("--noEmit",)),
        ("vite", node_modules / "vite/bin/vite.js", ("build",)),
    )
    for label, entrypoint, arguments in steps:
        script = _regular_file(entrypoint, label=f"{label} entrypoint")
        _run(
            (str(node), str(script), *arguments),
            cwd=root,
            environment=environment,
            timeout_seconds=BUILD_STEP_TIMEOUT_SECONDS,
            label=f"Web Shell locked {label} step",
            log_path=log_directory / (label + ".log") if log_directory is not None else None,
        )
    if _source_snapshot(root) != source:
        raise WebShellOfflineNpmError("Web Shell build changed package inputs")
    # Vite bundles its configuration here and removes the file after loading it,
    # but leaves the empty directory. It is not an installed dependency. Remove
    # only that empty directory; an alias or retained file remains a hard failure.
    vite_temporary = node_modules / ".vite-temp"
    if vite_temporary.exists() or vite_temporary.is_symlink():
        try:
            vite_temporary.rmdir()
        except OSError as exc:
            raise WebShellOfflineNpmError("Web Shell Vite temporary output did not settle") from exc
    return _directory(root / "dist", label="Web Shell dist")


def closed_npm_environment(*, home: Path, temporary: Path) -> dict[str, str]:
    """Return the exact content-silent environment used by offline npm children."""

    environment = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(temporary),
        "NO_COLOR": "1",
        "NPM_CONFIG_AUDIT": "false",
        "NPM_CONFIG_FUND": "false",
        "NPM_CONFIG_LOGS_DIR": str(home / "npm-logs"),
        "NPM_CONFIG_OFFLINE": "true",
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
    }
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


def _source_snapshot(root: Path) -> tuple[bytes, bytes]:
    try:
        package = capture_regular_file(
            root / "package.json",
            role="Web Shell package.json",
            maximum=16 * 1024 * 1024,
        )
        lock = capture_regular_file(
            root / "package-lock.json",
            role="Web Shell package lock",
            maximum=16 * 1024 * 1024,
        )
    except LegalInputError as exc:
        raise WebShellOfflineNpmError("Web Shell package inputs are unavailable") from exc
    return package, lock


def _run(
    arguments: tuple[str, ...],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: int,
    label: str,
    log_path: Path | None = None,
) -> None:
    try:
        options = dict(
            cwd=cwd,
            environment=environment,
            timeout_seconds=timeout_seconds,
            label=label,
            child_umask=0o077,
        )
        if log_path is None:
            run_captured_process(arguments, **options)
        else:
            with log_path.open("xb") as log:
                result = run_process_with_logged_output(
                    arguments,
                    **options,
                    log_descriptor=log.fileno(),
                    maximum_stdout_bytes=1024 * 1024,
                    maximum_stderr_bytes=1024 * 1024,
                    heartbeat_seconds=30,
                    heartbeat=lambda *_: print(label + " running", flush=True),
                )
            if result.returncode:
                raise ReleaseValidationError(f"{label} failed; inspect {log_path.name}")
    except ReleaseValidationError as exc:
        raise WebShellOfflineNpmError(f"{label} failed") from exc


def _regular_executable(path: Path, *, label: str) -> Path:
    resolved = _regular_file(path, label=label)
    if not os.access(resolved, os.X_OK):
        raise WebShellOfflineNpmError(f"{label} is not executable")
    return resolved


def _regular_file(path: Path, *, label: str) -> Path:
    try:
        resolved = canonical_existing_path(path, role=label)
        status = resolved.lstat()
    except (LegalInputError, OSError) as exc:
        raise WebShellOfflineNpmError(f"{label} is unavailable") from exc
    if not resolved.is_file() or status.st_nlink != 1 or resolved.is_symlink():
        raise WebShellOfflineNpmError(f"{label} is not a canonical regular file")
    return resolved


def _directory(path: Path, *, label: str) -> Path:
    try:
        resolved = canonical_existing_path(path, role=label)
    except LegalInputError as exc:
        raise WebShellOfflineNpmError(f"{label} is unavailable") from exc
    if not resolved.is_dir() or resolved.is_symlink():
        raise WebShellOfflineNpmError(f"{label} is not a canonical directory")
    return resolved


__all__ = (
    "WebShellOfflineNpmError",
    "closed_npm_environment",
    "install_locked_dependencies",
    "run_locked_build",
)
