"""Same-user exec handoff after exact Core/Shell update settlement."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
import threading
from contextlib import suppress
from pathlib import Path

from .application import ApplicationCustodyError, application_child

_LOG = logging.getLogger(__name__)
_LIMIT = 16 * 1024 * 1024


def _image_digest(descriptor: int, size: int) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        block = os.pread(descriptor, min(65536, size - offset), offset)
        if not block:
            raise OSError("Native update image is incomplete.")
        digest.update(block)
        offset += len(block)
    return digest.hexdigest()


class NativeUpdateHandoff:
    """A staged native image, never an installation or storage-admission grant."""

    def __init__(self, path, identity, digest, runtime_gate, storage_gate, listeners):
        self._path = path
        self._identity = identity
        self._digest = digest
        self._runtime_gate = runtime_gate
        self._storage_gate = storage_gate
        self._listeners = listeners
        self._failed = False

    def close(self):
        with suppress(FileNotFoundError):
            value = self._path.lstat()
            if (value.st_dev, value.st_ino) == self._identity:
                self._path.unlink()

    def _verify_image(self):
        descriptor = os.open(self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            value = os.fstat(descriptor)
            if (
                not stat.S_ISREG(value.st_mode)
                or stat.S_IMODE(value.st_mode) != 0o500
                or value.st_uid != os.getuid()
                or value.st_nlink != 1
                or (value.st_dev, value.st_ino) != self._identity
                or not 0 < value.st_size <= _LIMIT
                or _image_digest(descriptor, value.st_size) != self._digest
            ):
                raise OSError("Native update image custody changed.")
        finally:
            os.close(descriptor)

    def perform(self, result) -> None:
        """Success replaces this process atomically; failure retains every original gate."""
        if self._failed or result.state != "stopped":
            return
        descriptors = []
        try:
            if threading.current_thread() is not threading.main_thread():
                raise OSError("Native update handoff requires the supervisor's main thread.")
            self._verify_image()
            # This validates the existing image lease and marks it close-on-exec;
            # it stays held until exec succeeds. No early unlock or path reopen.
            application_child({})
            directory, storage = self._storage_gate.duplicate_native_update_handles()
            descriptors.extend((directory, storage))
            runtime = self._runtime_gate.duplicate_native_handle()
            descriptors.append(runtime)
            listeners = []
            for listener in self._listeners:
                duplicate = os.dup(listener.fileno())
                descriptors.append(duplicate)
                listeners.append(duplicate)
            read_end, write_end = os.pipe()
            descriptors.extend((read_end, write_end))
            payload = {
                "schema": "branespace.native_update_hold.v1",
                "directory_fd": directory,
                "runtime_fd": runtime,
                "storage_fd": storage,
                "control_fd": listeners[0],
                "core_fd": listeners[1],
                "shell_fd": listeners[2],
                "generation_id": result.generation_id,
                "update_id": result.update_id,
                "selection_digest": result.selection_digest,
            }
            raw = json.dumps(
                payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")
            ).encode("ascii")
            if not 0 < len(raw) <= 4096 or os.write(write_end, raw) != len(raw):
                raise OSError("Native update handoff is incomplete.")
            os.close(write_end)
            descriptors.remove(write_end)
            for descriptor in descriptors:
                os.set_inheritable(descriptor, True)
            os.execve(
                self._path,
                [str(self._path), "--branespace-update-hold", str(read_end), str(len(raw))],
                {"LANG": "C", "LC_ALL": "C"},
            )
        except Exception as exc:
            self._failed = True
            _LOG.error("native_update_handoff_failure exception_family=%s", type(exc).__name__)
        finally:
            for descriptor in descriptors:
                with suppress(OSError):
                    os.close(descriptor)


def prepare_update_handoff(*, directory: Path, runtime_gate, storage_gate, listeners):
    """Stage the currently leased native command before exposing a live session."""
    try:
        source = application_child({})["pass_fds"]
        if not source:
            return None
        if storage_gate is None or len(source) != 1:
            raise OSError("Native update custody is unavailable.")
        source = source[0]
        directory = directory.resolve(strict=True)
        parent = directory.lstat()
        if (
            not stat.S_ISDIR(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) != 0o700
            or parent.st_uid != os.getuid()
        ):
            raise OSError("Native update staging directory is not private.")
        before = os.fstat(source)
        if not 0 < before.st_size <= _LIMIT:
            raise OSError("Native update image size is invalid.")
        path = directory / "BranespaceUpdateHold"
        descriptor = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
        )
        identity = None
        try:
            opened = os.fstat(descriptor)
            identity = (opened.st_dev, opened.st_ino)
            offset = 0
            while offset < before.st_size:
                block = os.pread(source, min(65536, before.st_size - offset), offset)
                if not block:
                    raise OSError("Native update image is incomplete.")
                pending = memoryview(block)
                while pending:
                    written = os.write(descriptor, pending)
                    if written <= 0:
                        raise OSError("Native update image could not be staged.")
                    pending = pending[written:]
                offset += len(block)
            after = os.fstat(source)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise OSError("Native update image changed during staging.")
            os.fchmod(descriptor, 0o500)
            os.fsync(descriptor)
            staged = NativeUpdateHandoff(
                path,
                identity,
                _image_digest(source, before.st_size),
                runtime_gate,
                storage_gate,
                listeners,
            )
            staged._verify_image()
            return staged
        except BaseException:
            with suppress(OSError):
                value = path.lstat()
                if (value.st_dev, value.st_ino) == identity:
                    path.unlink()
            raise
        finally:
            os.close(descriptor)
    except ApplicationCustodyError as exc:
        raise OSError("Native update image custody is unavailable.") from exc
