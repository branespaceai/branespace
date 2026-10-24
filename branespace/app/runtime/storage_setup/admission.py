"""Recognize an uninitialized native launch without treating recovery as blank."""

import os
import stat
from pathlib import Path

from branespace.bootstrap.home.installed_runtime import (
    INSTALLED_RUNTIME_FILENAME,
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

# These empty locks are created by the launcher and read-only setup inspection,
# before a provider is selected. They are bookkeeping, not storage evidence.
_LAUNCHER_LOCKS = frozenset(
    Path("config") / name
    for name in (
        "installed-runtime.lock",
        "installed-runtime-metadata.lock",
        "core-runtime.lock",
        "core-runtime-admission.lock",
        "core-storage.lock",
    )
)
_LAUNCHER_METADATA = Path("config") / INSTALLED_RUNTIME_FILENAME


def is_storage_setup_launch(home: Path, *, explicit: bool = False) -> bool:
    """Route an uninitialized home, including a previously viewed setup, to setup.

    Routing grants no mutation authority. Setup still takes exclusive custody
    and revalidates the target. Data, selections, setup intents, unknown entries
    and indirect paths require explicit native recovery selection.
    """
    if type(explicit) is not bool:
        raise ValueError("Storage setup selection is invalid.")
    if explicit:
        return True
    try:
        if not stat.S_ISDIR(home.lstat().st_mode):
            return False
    except FileNotFoundError:
        return True
    allowed = {Path(name) for name in BRANESPACE_HOME_DIRS}
    pending = [home]
    try:
        while pending:
            for entry in pending.pop().iterdir():
                relative = entry.relative_to(home)
                status = entry.lstat()
                if relative in allowed and stat.S_ISDIR(status.st_mode):
                    pending.append(entry)
                    continue
                if not _private_file(entry, status):
                    return False
                if relative in _LAUNCHER_LOCKS and status.st_size == 0:
                    continue
                if relative == _LAUNCHER_METADATA:
                    metadata = load_installed_runtime_metadata(home)
                    if metadata is not None and not metadata.initial_pairing_issued:
                        continue
                return False
    except OSError, InstalledRuntimeMetadataError, CoreStorageUnavailable:
        return False
    return True


def _private_file(path: Path, status: os.stat_result) -> bool:
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        return False
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import private_directory

        # Windows chmod bits do not describe ACL custody. Use the same native
        # handle checks as the launcher that created these private records.
        with private_directory(path.parent) as directory:
            api = directory.api
            with api.opened(directory.handle, path.name, directory=False) as handle:
                facts = api.facts(handle)
                api.no_named_streams(handle, facts)
                return (
                    not facts.directory
                    and facts.size == status.st_size
                    and api.security.inspect(handle) == "mutable"
                )
    return (
        os.name == "posix"
        and stat.S_IMODE(status.st_mode) == 0o600
        and status.st_uid == os.getuid()
    )
