"""Clean Git source custody for Web Shell legal evidence."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import (
    git_object_authority_snapshot,
    require_git_object_authority_current,
    verify_exact_pinned_worktree,
)
from tools.release_foundation.trusted_tools import trusted_git_environment, trusted_git_executable
from tools.web_shell.legal.web_shell_legal_support import LegalInputError, capture_regular_file

MAX_SOURCE_FILE_BYTES = 16 * 1024 * 1024
PACKAGE_JSON_PATH = "shell/web/package.json"
PACKAGE_LOCK_PATH = "shell/web/package-lock.json"
PROJECT_LICENSE_PATH = "LICENSE"
PROJECT_COPYRIGHT_PATH = "docs/legal/COPYRIGHT"
PROJECT_LICENSING_PATH = "LICENSING.md"
PROJECT_NOTICE_PATH = "docs/legal/NOTICE"


@dataclass(frozen=True, slots=True)
class GitLegalSource:
    root: Path
    commit: str
    package_json: bytes
    package_lock: bytes
    project_license: bytes
    project_copyright: bytes
    project_licensing: bytes
    project_notice: bytes


def capture_clean_git_legal_source(repository: Path) -> GitLegalSource:
    """Prove a clean exact checkout and capture its canonical legal inputs."""

    try:
        commit = _trusted_head(repository)
        root = verify_exact_pinned_worktree(repository, commit, "Web Shell legal source")
        values = tuple(
            capture_regular_file(
                root / relative,
                role=f"Web Shell legal source {relative}",
                maximum=MAX_SOURCE_FILE_BYTES,
            )
            for relative in (
                PACKAGE_JSON_PATH,
                PACKAGE_LOCK_PATH,
                PROJECT_LICENSE_PATH,
                PROJECT_COPYRIGHT_PATH,
                PROJECT_LICENSING_PATH,
                PROJECT_NOTICE_PATH,
            )
        )
        if _trusted_head(root) != commit:
            raise LegalInputError("Web Shell legal source HEAD changed during capture")
    except ReleaseValidationError as exc:
        raise LegalInputError("Web Shell legal source must be an exact clean Git checkout") from exc
    if any(not value for value in values):
        raise LegalInputError("Web Shell legal source contains an empty required legal input")
    return GitLegalSource(root, commit, *values)


def _trusted_head(repository: Path) -> str:
    authority = git_object_authority_snapshot(repository)
    raw = run_captured_process_bytes(
        (
            trusted_git_executable(),
            "-C",
            str(repository),
            "--literal-pathspecs",
            "rev-parse",
            "--verify",
            "HEAD^{commit}",
        ),
        cwd=repository,
        environment=trusted_git_environment(),
        timeout_seconds=60,
        label="Web Shell legal source Git inspection",
        maximum_bytes=256,
    )
    require_git_object_authority_current(repository, authority)
    try:
        commit = raw.decode("ascii").strip()
    except UnicodeError as exc:
        raise ReleaseValidationError(
            "trusted Git returned an invalid Web Shell legal HEAD"
        ) from exc
    if len(commit) != 40 or any(character not in "0123456789abcdef" for character in commit):
        raise ReleaseValidationError("trusted Git returned an invalid Web Shell legal HEAD")
    return commit
