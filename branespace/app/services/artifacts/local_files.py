from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

from .commands import MAX_ARTIFACT_CONTENT_BYTES, ArtifactImportError


def read_local_artifact_file(path: Path) -> bytes:
    selected = Path(path).expanduser()
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(selected, flags)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.EMLINK}:
            raise ArtifactImportError("artifact import does not follow symbolic links.") from None
        raise ArtifactImportError("artifact file could not be opened.") from None

    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ArtifactImportError("artifact import requires a regular file.")
        if before.st_size > MAX_ARTIFACT_CONTENT_BYTES:
            raise ArtifactImportError("artifact content exceeds the 16 MiB import limit.")
        content = _read_bounded(descriptor)
        after = os.fstat(descriptor)
        if _file_identity(before) != _file_identity(after) or len(content) != after.st_size:
            raise ArtifactImportError("artifact file changed while it was being read.")
        return content
    except OSError:
        raise ArtifactImportError("artifact file could not be read.") from None
    finally:
        os.close(descriptor)


def _read_bounded(descriptor: int) -> bytes:
    content = bytearray()
    while True:
        chunk = os.read(descriptor, min(1024 * 1024, MAX_ARTIFACT_CONTENT_BYTES + 1 - len(content)))
        if not chunk:
            return bytes(content)
        content.extend(chunk)
        if len(content) > MAX_ARTIFACT_CONTENT_BYTES:
            raise ArtifactImportError("artifact content exceeds the 16 MiB import limit.")


def _file_identity(value: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )
