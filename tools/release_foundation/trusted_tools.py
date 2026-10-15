"""Authenticated system-tool authority for qualified release subprocesses."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

TRUSTED_GIT = Path("/usr/bin/git")
TRUSTED_SYSTEM_PATH = "/usr/bin:/bin"
_TRUSTED_GIT_CONFIG = (
    ("core.autocrlf", "false"),
    ("core.filemode", "true"),
    ("core.fsmonitor", "false"),
    ("core.hooksPath", "/dev/null"),
    ("core.untrackedCache", "false"),
    ("core.useReplaceRefs", "false"),
)


def trusted_git_executable() -> str:
    """Return the literal protected Git path after validating its filesystem identity."""

    try:
        status = TRUSTED_GIT.lstat()
    except OSError as exc:
        raise ReleaseValidationError("trusted system Git is unavailable") from exc
    # Python exposes the constant on Linux too, but st_flags is platform-specific.
    # Keep macOS's protected-file requirement; Unix ownership/mode checks apply below.
    restricted = getattr(stat, "SF_RESTRICTED", 0) if sys.platform == "darwin" else 0
    if (
        not stat.S_ISREG(status.st_mode)
        or status.st_uid != 0
        or stat.S_IMODE(status.st_mode) & 0o022
        or not stat.S_IMODE(status.st_mode) & 0o111
        or (restricted and not getattr(status, "st_flags", 0) & restricted)
    ):
        raise ReleaseValidationError("trusted system Git has an unsafe filesystem identity")
    return str(TRUSTED_GIT)


def trusted_git_environment() -> dict[str, str]:
    """Return a non-ambient Git environment with user/system configuration disabled."""

    environment = {
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "/usr/bin/cat",
        "GIT_TERMINAL_PROMPT": "0",
        "LANG": "C",
        "LC_ALL": "C",
        "PATH": TRUSTED_SYSTEM_PATH,
        "TMPDIR": "/tmp",
    }
    environment["GIT_CONFIG_COUNT"] = str(len(_TRUSTED_GIT_CONFIG))
    for index, (key, value) in enumerate(_TRUSTED_GIT_CONFIG):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    return environment


def sanitized_release_environment() -> dict[str, str]:
    """Keep only bounded locale/temp state while fixing PATH and Python bytecode policy."""

    allowed = ("LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "TERM", "TMPDIR", "TZ")
    environment = {key: os.environ[key] for key in allowed if key in os.environ}
    environment.update(trusted_git_environment())
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment
