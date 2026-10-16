"""Native private operational custody for the personal Windows desktop runtime."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from pathlib import Path

from branespace.bootstrap.windows.custody import (
    WindowsBootstrapBusyError,
    ensure_private_home,
    locked_directory,
)
from branespace.bootstrap.windows.custody import (
    private_directory as retained_directory,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .files import DesktopServiceError

_MAX_BYTES = 64 * 1024


def _file_error(error: CoreStorageUnavailable | OSError, code: str) -> None:
    # A missing directory is absence, not an unsafe existing registration. Do
    # not flatten a rejected ACL, reparse, stream or native identity into absence.
    if isinstance(error, FileNotFoundError) or isinstance(error.__cause__, FileNotFoundError):
        raise FileNotFoundError from error
    raise DesktopServiceError(code) from error


def private_directory(path: Path, *, create: bool = False) -> None:
    try:
        if create:
            # Only missing components get a protected current-user/admin DACL;
            # existing profile and application directories are never chmod-ed.
            ensure_private_home(path, ())
        else:
            with retained_directory(path):
                pass
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_path")


def read_bytes(path: Path) -> bytes:
    try:
        with retained_directory(path.parent) as directory:
            raw = directory.read(path.name, _MAX_BYTES)
            if raw is None:
                raise FileNotFoundError
            return raw
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_file")


def write_bytes(path: Path, raw: bytes, *, replace: bool = False) -> None:
    if not 0 < len(raw) <= _MAX_BYTES:
        raise DesktopServiceError("invalid_service_file")
    try:
        with retained_directory(path.parent) as directory:
            existing = directory.read(path.name, _MAX_BYTES)
            if existing is not None and not replace:
                if existing != raw:
                    raise DesktopServiceError("registration_changed")
                return
            # No-clobber publication and replacement use the retained directory
            # and native rename. An ambiguous publication never retries itself.
            directory.publish(path.name, raw, _MAX_BYTES, replace=replace)
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_file")


@contextmanager
def locked(path: Path):
    with ExitStack() as stack:
        try:
            stack.enter_context(
                locked_directory(path.parent, filename=path.name, exclusive=True, create=True)
            )
        except WindowsBootstrapBusyError as error:
            raise DesktopServiceError("service_busy") from error
        except (CoreStorageUnavailable, OSError) as error:
            _file_error(error, "unsafe_service_file")
        # Exceptions from the caller's operation retain their own meaning;
        # only lock acquisition failures are classified as custody failures.
        yield
