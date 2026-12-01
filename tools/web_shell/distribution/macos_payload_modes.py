"""Ordinary-user access to a root-installed macOS distribution."""

import stat
from itertools import chain
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError


def installed_file_mode(mode: int) -> int:
    if not 0 <= mode <= 0o777 or mode & 0o022:
        raise ReleaseValidationError("unsafe file permissions in macOS preparation")
    return 0o444 | (mode & 0o200) | (0o111 if mode & 0o111 else 0)


def installed_inventory(records: dict) -> dict:
    """Keep preparation bytes, link targets and executable intent exactly bound."""
    return {
        name: {**entry, "mode": installed_file_mode(entry["mode"])}
        if isinstance(entry, dict) and type(entry.get("mode")) is int
        else entry
        for name, entry in records.items()
    }


def distribution_modes(app: Path, *, prepare: bool = False) -> None:
    """Apply modes only to the private distributable copy, or strictly check it."""
    if app.resolve(strict=True) != app or not stat.S_ISDIR(app.lstat().st_mode):
        raise ReleaseValidationError("macOS application requires a physical directory")
    for path in chain((app,), app.rglob("*")):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            continue  # The independent tree validator admits internal links only.
        if stat.S_ISDIR(info.st_mode):
            expected = 0o555 | (info.st_mode & 0o200)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            expected = installed_file_mode(stat.S_IMODE(info.st_mode))
        else:
            raise ReleaseValidationError("unsupported entry in macOS application")
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o7022:
            raise ReleaseValidationError("unsafe permissions in macOS application")
        if mode != expected:
            if not prepare:
                raise ReleaseValidationError("macOS application is inaccessible to installed users")
            path.chmod(expected, follow_symlinks=False)
