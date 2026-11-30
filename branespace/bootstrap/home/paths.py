from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

APP_HOME_DIRNAME = ".branespace"
PRIVATE_DIRECTORY_MODE = 0o700
EMPTY_HOME_REQUIRED = "Select a new or empty home under your own control."

BRANESPACE_HOME_DIRS = (
    "config",
    "data",
    "objects",
    "plugins",
    "plugins/installed",
    "plugins/enabled",
    "runs",
    "secrets",
    "logs",
)


def default_home() -> Path:
    """Return the default local-first Branespace home directory."""
    return Path.home() / APP_HOME_DIRNAME


def resolve_home(home: Path | None = None) -> Path:
    selected = home if home is not None else default_home()
    if os.name == "nt":
        # Preserve components for native no-reparse inspection. Resolving here
        # would silently turn a junction into a different admitted home.
        return selected.expanduser().absolute()
    return selected.expanduser().resolve()


def expected_directories(home: Path) -> Iterable[Path]:
    for relative_dir in BRANESPACE_HOME_DIRS:
        yield home / relative_dir


def ensure_home(home: Path | None = None, *, require_empty: bool = False) -> Path:
    app_home = resolve_home(home)
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import ensure_private_home

        ensure_private_home(app_home, BRANESPACE_HOME_DIRS, require_empty=require_empty)
        return app_home
    if os.name != "posix":
        if require_empty:
            raise OSError("Private empty home admission is unavailable on this platform.")
        _ensure_private_directory_path(app_home)
        for directory in expected_directories(app_home):
            _ensure_private_directory_path(directory)
        return app_home

    home_descriptor = _open_or_create_private_absolute_directory(
        app_home, require_empty=require_empty
    )
    try:
        for relative_directory in BRANESPACE_HOME_DIRS:
            _ensure_private_relative_directory(
                home_descriptor,
                Path(relative_directory).parts,
            )
        _validate_exact_home_tree(home_descriptor, app_home)
    finally:
        os.close(home_descriptor)
    return app_home


def _open_or_create_private_absolute_directory(directory: Path, *, require_empty: bool) -> int:
    if not directory.is_absolute() or directory.parent == directory:
        raise ValueError("Branespace home must be a non-root absolute path.")

    descriptor = _open_directory(Path(directory.anchor))
    components = directory.parts[1:]
    try:
        for index, component in enumerate(components):
            if require_empty:
                parent = os.fstat(descriptor)
                if parent.st_uid not in {0, os.getuid()} or (
                    parent.st_mode & 0o022 and not parent.st_mode & stat.S_ISVTX
                ):
                    raise FileExistsError(EMPTY_HOME_REQUIRED)
            is_home = index == len(components) - 1
            next_descriptor = (
                _open_or_create_private_directory_at(
                    descriptor, component, require_empty=require_empty
                )
                if is_home
                else _open_or_create_ancestor_directory_at(descriptor, component)
            )
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _ensure_private_relative_directory(
    home_descriptor: int,
    components: tuple[str, ...],
) -> None:
    if not components:
        raise ValueError("Branespace home directory identity is invalid.")
    descriptor = os.dup(home_descriptor)
    try:
        for component in components:
            next_descriptor = _open_or_create_private_directory_at(descriptor, component)
            os.close(descriptor)
            descriptor = next_descriptor
    finally:
        os.close(descriptor)


def _open_or_create_ancestor_directory_at(parent_descriptor: int, name: str) -> int:
    try:
        descriptor = _open_directory_at(parent_descriptor, name)
    except FileNotFoundError:
        with suppress(FileExistsError):
            os.mkdir(name, mode=PRIVATE_DIRECTORY_MODE, dir_fd=parent_descriptor)
        descriptor = _open_directory_at(parent_descriptor, name)
    try:
        # Repeat both acknowledgements even when the ancestor now exists. It
        # may be the result of an earlier mkdir whose parent fsync failed, and
        # a retry must not report success without healing that uncertainty.
        _fsync_directory_descriptor(descriptor)
        _fsync_directory_descriptor(parent_descriptor)
        _require_linked_directory_at(parent_descriptor, name, descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_or_create_private_directory_at(
    parent_descriptor: int, name: str, *, require_empty: bool = False
) -> int:
    try:
        descriptor = _open_directory_at(parent_descriptor, name)
    except FileNotFoundError:
        with suppress(FileExistsError):
            os.mkdir(name, mode=PRIVATE_DIRECTORY_MODE, dir_fd=parent_descriptor)
        descriptor = _open_directory_at(parent_descriptor, name)
    try:
        if require_empty:
            info = os.fstat(descriptor)
            with os.scandir(descriptor) as entries:
                if info.st_uid != os.getuid() or info.st_mode & 0o022 or next(entries, None):
                    raise FileExistsError(EMPTY_HOME_REQUIRED)
            _require_linked_directory_at(parent_descriptor, name, descriptor)
        os.fchmod(descriptor, PRIVATE_DIRECTORY_MODE)
        # Persist the private mode on the directory inode, then persist its
        # entry in the containing directory. Both are repeated on every init
        # so a retry heals an earlier unacknowledged fsync.
        _fsync_directory_descriptor(descriptor)
        _fsync_directory_descriptor(parent_descriptor)
        _require_linked_directory_at(
            parent_descriptor,
            name,
            descriptor,
            required_mode=PRIVATE_DIRECTORY_MODE,
        )
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise NotADirectoryError(f"Branespace home path is not a directory: {path}") from None
        raise
    return _require_directory_descriptor(descriptor, path)


def _open_directory_at(parent_descriptor: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise NotADirectoryError(f"Branespace home path is not a directory: {name}") from None
        raise
    return _require_directory_descriptor(descriptor, Path(name))


def _require_directory_descriptor(descriptor: int, path: Path) -> int:
    try:
        status = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise NotADirectoryError(f"Branespace home path is not a directory: {path}")
    return descriptor


def _validate_exact_home_tree(home_descriptor: int, app_home: Path) -> None:
    _require_linked_directory_path(
        app_home,
        home_descriptor,
        required_mode=PRIVATE_DIRECTORY_MODE,
    )
    for relative_directory in BRANESPACE_HOME_DIRS:
        descriptor = os.dup(home_descriptor)
        try:
            for component in Path(relative_directory).parts:
                child_descriptor = _open_directory_at(descriptor, component)
                try:
                    _require_linked_directory_at(
                        descriptor,
                        component,
                        child_descriptor,
                        required_mode=PRIVATE_DIRECTORY_MODE,
                    )
                except BaseException:
                    os.close(child_descriptor)
                    raise
                os.close(descriptor)
                descriptor = child_descriptor
        finally:
            os.close(descriptor)
    _require_linked_directory_path(
        app_home,
        home_descriptor,
        required_mode=PRIVATE_DIRECTORY_MODE,
    )


def _require_linked_directory_at(
    parent_descriptor: int,
    name: str,
    descriptor: int,
    *,
    required_mode: int | None = None,
) -> None:
    try:
        named_status = os.stat(
            name,
            dir_fd=parent_descriptor,
            follow_symlinks=False,
        )
        opened_status = os.fstat(descriptor)
    except OSError as error:
        raise NotADirectoryError(f"Branespace home path changed while opening: {name}") from error
    if (
        not stat.S_ISDIR(named_status.st_mode)
        or not stat.S_ISDIR(opened_status.st_mode)
        or _directory_identity(named_status) != _directory_identity(opened_status)
        or required_mode is not None
        and stat.S_IMODE(opened_status.st_mode) != required_mode
    ):
        raise NotADirectoryError(f"Branespace home path changed while opening: {name}")


def _require_linked_directory_path(
    path: Path,
    descriptor: int,
    *,
    required_mode: int | None = None,
) -> None:
    try:
        named_status = os.stat(path, follow_symlinks=False)
        opened_status = os.fstat(descriptor)
    except OSError as error:
        raise NotADirectoryError(f"Branespace home path changed while opening: {path}") from error
    if (
        not stat.S_ISDIR(named_status.st_mode)
        or not stat.S_ISDIR(opened_status.st_mode)
        or _directory_identity(named_status) != _directory_identity(opened_status)
        or required_mode is not None
        and stat.S_IMODE(opened_status.st_mode) != required_mode
    ):
        raise NotADirectoryError(f"Branespace home path changed while opening: {path}")


def _directory_identity(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _fsync_directory_descriptor(descriptor: int) -> None:
    try:
        os.fsync(descriptor)
    except OSError as error:
        if not _directory_fsync_is_unsupported(error):
            raise


def _directory_fsync_is_unsupported(error: OSError) -> bool:
    unsupported_errnos = frozenset(
        value
        for value in (
            errno.EINVAL,
            getattr(errno, "ENOTSUP", None),
            getattr(errno, "EOPNOTSUPP", None),
        )
        if value is not None
    )
    return error.errno in unsupported_errnos


def _required_open_flag(name: str) -> int:
    value = getattr(os, name, None)
    if type(value) is not int or value == 0:
        raise OSError(
            errno.ENOTSUP,
            f"required Branespace home filesystem flag is unavailable: {name}",
        )
    return value


def _ensure_private_directory_path(directory: Path) -> None:
    directory.mkdir(mode=PRIVATE_DIRECTORY_MODE, parents=True, exist_ok=True)
    directory_status = directory.lstat()
    if not stat.S_ISDIR(directory_status.st_mode):
        raise NotADirectoryError(f"Branespace home path is not a directory: {directory}")
    directory.chmod(PRIVATE_DIRECTORY_MODE)
