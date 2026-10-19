"""Private external admission directory custody; never part of a Core archive."""

import os
import stat
from contextlib import contextmanager, suppress
from pathlib import Path

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def _require_external_path(home: Path, path: Path) -> None:
    if (
        not path.is_absolute()
        or path == home
        or path.is_relative_to(home)
        or home.is_relative_to(path)
    ):
        raise CoreStorageUnavailable("History admission must be outside the Core home.")


def require_external_directory(home: Path, path: Path) -> None:
    _require_external_path(home, path)
    try:
        if path.resolve(strict=True) != path or home.resolve(strict=True) != home:
            raise CoreStorageUnavailable("History admission path custody is invalid.")
    except OSError:
        raise CoreStorageUnavailable("History admission directory is unavailable.") from None


@contextmanager
def anchor_directory(home: Path, path: Path, *, exclusive: bool, create: bool = False):
    """Keep the exact stable lock inode through the complete admitted operation."""
    _require_external_path(home, path)
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import locked_directory

        with locked_directory(
            path,
            filename="admission.lock",
            exclusive=exclusive,
            create=create,
            create_directory=create,
        ) as directory:
            require_external_directory(home, path)
            yield directory
        return
    if os.name != "posix":
        raise CoreStorageUnavailable("History admission is unavailable on this host.")
    import fcntl

    directory = lock = None
    admitted = False
    try:
        if create:
            if not path.is_absolute():
                raise CoreStorageUnavailable("History admission path must be absolute.")
            with suppress(FileExistsError):
                path.mkdir(mode=0o700)
        require_external_directory(home, path)
        directory = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
        status = os.fstat(directory)
        if stat.S_IMODE(status.st_mode) != 0o700 or status.st_uid != os.getuid():
            raise CoreStorageUnavailable("History admission directory is not private.")
        flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            try:
                lock = os.open(
                    "admission.lock", flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
                )
            except FileExistsError:
                lock = os.open("admission.lock", flags, dir_fd=directory)
        else:
            lock = os.open("admission.lock", flags, dir_fd=directory)
        opened = os.fstat(lock)
        if (
            not stat.S_ISREG(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o600
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
        ):
            raise CoreStorageUnavailable("History admission lock custody is invalid.")
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CoreStorageUnavailable("History admission or restoration is active.") from None
        named = os.stat("admission.lock", dir_fd=directory, follow_symlinks=False)
        named_directory = path.lstat()
        if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino) or (
            status.st_dev,
            status.st_ino,
        ) != (named_directory.st_dev, named_directory.st_ino):
            raise CoreStorageUnavailable("History admission custody changed.")
        admitted = True
        yield directory
    except OSError as exc:
        if admitted:
            raise
        raise CoreStorageUnavailable("History admission custody is unavailable.") from exc
    finally:
        if lock is not None:
            os.close(lock)
        if directory is not None:
            os.close(directory)


def anchor_names(directory):
    """Enumerate the retained directory, never reopen a caller-supplied path."""
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import WindowsBootstrapDirectory

        if type(directory) is not WindowsBootstrapDirectory:
            raise CoreStorageUnavailable("History admission custody is invalid.")
        yield from directory.names()
        return
    with os.scandir(directory) as entries:
        for entry in entries:
            yield entry.name
