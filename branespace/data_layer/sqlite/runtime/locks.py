"""Same-host SQLite managed locks. Network filesystems are not admitted."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError


class FileLock:
    def __init__(self, path: Path, *, shared: bool = False) -> None:
        self._fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        self._pid = os.getpid()
        try:
            fcntl.flock(self._fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BaseException:
            os.close(self._fd)
            self._fd = None
            raise NamespaceAdmissionError("Managed namespace is already in use.") from None

    def require_active(self) -> None:
        if self._fd is None or self._pid != os.getpid():
            raise NamespaceAdmissionError("Managed owner handle is no longer active.")
        os.fstat(self._fd)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


@contextmanager
def file_lock(path: Path, *, shared: bool = False):
    lock = FileLock(path, shared=shared)
    try:
        yield lock
    finally:
        lock.close()
