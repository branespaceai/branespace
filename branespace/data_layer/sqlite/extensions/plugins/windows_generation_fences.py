"""Native Windows custody for the existing local Memory coordination files.

SQLite owns cross-process locking. These retained handles supply protected ACLs,
no-reparse path traversal and deletion denial; they hold no corpus data or grants.
"""

from __future__ import annotations

import re
from contextlib import suppress
from pathlib import Path

from branespace.data_layer.native_files.windows import _parts, _private
from branespace.data_layer.native_files.windows_api import WindowsDatabaseApi

_DIRECTORIES = ("runs", "coordination", "memory-active-generation-v1")
_FILENAME = re.compile(r"(?:provider|scope)-[0-9a-f]{64}\.sqlite3\Z")
_ERROR = "Memory coordination file custody is unavailable."


class WindowsMemoryFenceFile:
    """Retain the exact private home, coordination directories and mutable file."""

    def __init__(self, path: Path) -> None:
        parts = _parts(path)
        if len(parts) < 6 or parts[-4:-1] != _DIRECTORIES or not _FILENAME.fullmatch(parts[-1]):
            raise OSError(_ERROR)
        self._api = WindowsDatabaseApi()
        self._handles: list[int] = []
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

    def release(self) -> None:
        remaining = []
        for handle in reversed(self._handles):
            try:
                self._api.close(handle)
            except BaseException:
                remaining.append(handle)
        self._handles = list(reversed(remaining))
        if remaining:
            raise OSError(_ERROR) from None
