"""Native Windows custody for the existing local Memory coordination files.

Native byte-range locks own exclusion. Retained handles supply protected ACLs,
no-reparse path traversal and deletion denial; they hold no corpus data or grants.
"""

from __future__ import annotations

import ctypes as c
import os
import re
from contextlib import suppress
from pathlib import Path

from branespace.data_layer.common.native_files.windows import _parts, _private
from branespace.data_layer.common.native_files.windows_api import WindowsDatabaseApi

_DIRECTORIES = ("runs", "coordination", "memory-active-generation-v2")
_FILENAME = re.compile(r"(?:provider|scope)-[0-9a-f]{64}\.lock\Z")
_ERROR = "Memory coordination file custody is unavailable."


class _Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("internal_high", c.c_size_t),
        ("offset", c.c_uint32),
        ("offset_high", c.c_uint32),
        ("event", c.c_void_p),
    ]


class WindowsMemoryFenceFile:
    """Retain the exact private home, coordination directories and mutable file."""

    def __init__(self, path: Path) -> None:
        parts = _parts(path)
        if len(parts) < 6 or parts[-4:-1] != _DIRECTORIES or not _FILENAME.fullmatch(parts[-1]):
            raise OSError(_ERROR)
        self._api = WindowsDatabaseApi()
        self._handles: list[int] = []
        self.descriptor = None
        self._private_identities: list[tuple[int, tuple[int, bytes]]] = []
        home_index = len(parts) - 5
        try:
            parent = None
            for index, name in enumerate(parts[:-1]):
                if index > home_index:
                    handle = self._open_managed(parent, name, directory=True)
                else:
                    handle = self._api.open(
                        parent, name, directory=True, writable=index == home_index
                    )
                self._handles.append(handle)
                if index == 0:
                    self._api.local_volume(handle)
                if index >= home_index:
                    self._retain_private_identity(handle)
                parent = handle
            handle = self._open_managed(parent, parts[-1], directory=False)
            self._handles.append(handle)
            self._retain_private_identity(handle)
            import msvcrt

            self.descriptor = msvcrt.open_osfhandle(
                handle, os.O_BINARY | os.O_NOINHERIT | os.O_RDWR
            )
            self._handles.pop()  # The CRT descriptor now owns this exact file handle.
            kernel = c.WinDLL("kernel32", use_last_error=True)
            args = [c.c_void_p, c.c_uint32, c.c_uint32, c.c_uint32, c.POINTER(_Overlapped)]
            self._lock_file = self._api._bind(
                kernel, "LockFileEx", [c.c_void_p, c.c_uint32, *args[1:]], c.c_int32
            )
            self._unlock_file = self._api._bind(kernel, "UnlockFileEx", args, c.c_int32)
            self._file_handle = handle
            self.require_active()
        except BaseException:
            with suppress(BaseException):
                self.release()
            raise

    def _open_managed(self, parent: int, name: str, *, directory: bool) -> int:
        try:
            return self._api.open(parent, name, directory=directory, writable=True)
        except FileNotFoundError:
            with self._api.security.descriptor("mutable") as descriptor:
                try:
                    return self._api.open(
                        parent, name, directory=directory, create=True, descriptor=descriptor
                    )
                except FileExistsError:
                    # Another admitted process may create the persistent file
                    # first. Open and validate it; never replace or repair it.
                    return self._api.open(parent, name, directory=directory, writable=True)

    def _retain_private_identity(self, handle: int) -> None:
        self._private_identities.append((handle, _private(self._api, handle).identity))

    def require_active(self) -> None:
        if not self._handles:
            raise OSError(_ERROR)
        for handle, identity in self._private_identities:
            if _private(self._api, handle).identity != identity:
                raise OSError(_ERROR)

    def try_lock(self, *, exclusive):
        overlap = _Overlapped()
        if self._lock_file(
            self._file_handle, 1 | (2 if exclusive else 0), 0, 256, 0, c.byref(overlap)
        ):
            return True
        error = c.get_last_error()
        if error == 33:  # ERROR_LOCK_VIOLATION; FAIL_IMMEDIATELY never queues a request.
            return False
        raise OSError(error, _ERROR)

    def unlock(self):
        overlap = _Overlapped()
        if not self._unlock_file(self._file_handle, 0, 256, 0, c.byref(overlap)):
            raise OSError(c.get_last_error(), _ERROR)

    def release(self) -> None:
        descriptor, self.descriptor = self.descriptor, None
        failed = False
        if descriptor is not None:
            try:
                os.close(descriptor)
            except BaseException:
                failed = True
        remaining = []
        for handle in reversed(self._handles):
            try:
                self._api.close(handle)
            except BaseException:
                remaining.append(handle)
        self._handles = list(reversed(remaining))
        if remaining or failed:
            raise OSError(_ERROR) from None
