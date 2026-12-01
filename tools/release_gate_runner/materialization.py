"""Private object-derived checkout materialization for ordinary direct gates."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import MONOREPO_ID
from tools.release_foundation.trusted_tools import trusted_git_executable
from tools.release_gate_runner.execution import run_captured_process

MATERIALIZATION_TIMEOUT_SECONDS = 300
# Git applies the launcher umask to new worktree blobs. The checkout is already
# enclosed by a private 0700 workspace, so fix only the Git child to canonical
# 0644/0755 modes while retaining the operator's restrictive parent umask.
_MATERIALIZATION_CHILD_UMASK = 0o022
_ROLE_PATTERN = re.compile(r"[a-z][a-z0-9_]+")


def materialize_pinned_checkout(
    source: Path,
    *,
    expected_commit: str,
    role: str,
    workspace: Path,
    environment: Mapping[str, str],
) -> Path:
    """Clone through Git objects, detach at the pin, and exact-scan the result."""

    if _ROLE_PATTERN.fullmatch(role) is None:
        raise ReleaseValidationError("direct gate materialized role is invalid")
    # Core's cross-repository test fixtures open this exact sibling of the Core checkout.
    destination = workspace / (MONOREPO_ID if role == MONOREPO_ID else f"checkout-{role}")
    if destination.exists() or destination.is_symlink():
        raise ReleaseValidationError("direct gate materialized checkout already exists")
    _git(
        (
            trusted_git_executable(),
            "clone",
            "--quiet",
            "--no-local",
            "--no-checkout",
            str(source),
            str(destination),
        ),
        cwd=workspace,
        environment=environment,
        label="direct gate object clone",
    )
    os.chmod(destination, 0o700)
    _git(
        (
            trusted_git_executable(),
            "-C",
            str(destination),
            "--literal-pathspecs",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.filemode=true",
            "checkout",
            "--quiet",
            "--detach",
            expected_commit,
        ),
        cwd=destination,
        environment=environment,
        label="direct gate exact checkout",
    )
    _git(
        (
            trusted_git_executable(),
            "-C",
            str(destination),
            "--literal-pathspecs",
            "fsck",
            "--strict",
            "--full",
            "--no-reflogs",
        ),
        cwd=destination,
        environment=environment,
        label="direct gate object verification",
    )
    return verify_exact_pinned_worktree(
        destination,
        expected_commit,
        "materialized direct gate repository",
    )


def _git(
    arguments: tuple[str, ...],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    label: str,
) -> None:
    run_captured_process(
        arguments,
        cwd=cwd,
        environment=environment,
        timeout_seconds=MATERIALIZATION_TIMEOUT_SECONDS,
        label=label,
        child_umask=_MATERIALIZATION_CHILD_UMASK,
    )


__all__ = ["materialize_pinned_checkout"]
