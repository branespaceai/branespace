"""Private, retained database files compatible with native Windows SQLite I/O.

The database adapter owns these handles. They grant no bootstrap, application,
or feature-plugin authority. SQLite retains responsibility for database locks.
"""

import os
import re
from contextlib import ExitStack, contextmanager
from pathlib import Path, PureWindowsPath

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .windows_api import WindowsDatabaseApi

_ERROR = "Private Windows database-file custody is unavailable."
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)


def _parts(path):
    parsed = PureWindowsPath(str(path))
    if (
        not isinstance(path, Path)
        or not parsed.is_absolute()
        or not re.fullmatch(r"[A-Za-z]:", parsed.drive)
        or not 3 <= len(parsed.parts) <= 256
    ):
        raise CoreStorageUnavailable(_ERROR)
    for name in parsed.parts[1:]:
        if (
            not name
            or name in {".", ".."}
            or len(name.encode("utf-16-le")) > 510
            or name.endswith((".", " "))
            or any(ord(char) < 32 or char in '/<>:"\\|?*' for char in name)
            or _RESERVED.fullmatch(name.split(".", 1)[0])
        ):
            raise CoreStorageUnavailable(_ERROR)
    return ("\\??\\" + parsed.anchor, *parsed.parts[1:])


def _private(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    if api.security.inspect(handle) != "mutable":
        raise CoreStorageUnavailable(_ERROR)
    return facts


@contextmanager
def private_database_file(path, *, create=False, writable=False):
    """Yield a non-inheritable binary descriptor and a live custody check.

    New files are exclusive and private from creation. Readers deny writers;
    mutable files allow SQLite's second write handle. All handles deny deletion
    and retain every no-reparse ancestor until the operation ends. Existing
    files with different permissions are rejected, never silently repaired.
    """
    import msvcrt

    parts = _parts(path)
    api = WindowsDatabaseApi()
    mutable = create or writable
    active = False
    try:
        with ExitStack() as stack:
            parent = None
            for index, name in enumerate(parts[:-1]):
                parent = stack.enter_context(
                    api.opened(parent, name, directory=True, writable=index == len(parts) - 2)
                )
                if index == 0:
                    api.local_volume(parent)
            parent_identity = _private(api, parent).identity
            with api.security.descriptor("mutable") as security:
                handle = api.open(
                    parent,
                    parts[-1],
                    directory=False,
                    create=create,
                    writable=mutable,
                    descriptor=security if create else None,
                )
            try:
                initial = _private(api, handle)
                descriptor = msvcrt.open_osfhandle(
                    handle, os.O_BINARY | os.O_NOINHERIT | (os.O_RDWR if mutable else os.O_RDONLY)
                )
            except BaseException:
                api.close(handle)
                raise
            # The CRT descriptor now owns the native handle, including close.
            stack.callback(os.close, descriptor)
            active = True

            def require_held():
                if not active:
                    raise CoreStorageUnavailable(_ERROR)
                try:
                    current = _private(api, handle)
                    if (
                        current.identity != initial.identity
                        or _private(api, parent).identity != parent_identity
                        or not mutable
                        and (current.size, current.write_time, current.change_time)
                        != (initial.size, initial.write_time, initial.change_time)
                    ):
                        raise CoreStorageUnavailable(_ERROR)
                except OSError:
                    raise CoreStorageUnavailable(_ERROR) from None

            try:
                require_held()
                yield descriptor, require_held
                require_held()
                if mutable:
                    os.fsync(descriptor)
                if create:
                    api.flush(parent)
            finally:
                active = False
    except OSError:
        raise CoreStorageUnavailable(_ERROR) from None
