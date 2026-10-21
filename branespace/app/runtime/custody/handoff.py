"""Platform resource handoff after exact Core/Shell update settlement."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import socket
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
    """Prepare the platform holder before exposing a live session."""
    if os.name == "nt":
        return WindowsUpdateHandoff(listeners[1:])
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


WINDOWS_LISTENER_SCHEMA = "branespace.windows_update_listeners.v1"
_WINDOWS_LISTENER_FIELDS = frozenset(
    {"schema", "request_id", "generation_id", "update_id", "selection_digest"}
)


def _windows_listener_request(value):
    from branespace.app.runtime.web_shell.control import WebShellControlError, WebShellUpdateRequest

    if (
        type(value) is not dict
        or set(value) != _WINDOWS_LISTENER_FIELDS
        or value["schema"] != WINDOWS_LISTENER_SCHEMA
    ):
        raise WebShellControlError("Windows update listener request is invalid.")
    return WebShellUpdateRequest(
        value["request_id"],
        "stop_update",
        value["generation_id"],
        value["update_id"],
        value["selection_digest"],
    )


def _windows_listener(listener):
    address = listener.getsockname()
    if (
        listener.family != socket.AF_INET
        or listener.type & 0xF != socket.SOCK_STREAM
        or type(address) is not tuple
        or len(address) != 2
        or address[0] != "127.0.0.1"
        or type(address[1]) is not int
        or not 0 < address[1] <= 65535
        or listener.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) != 1
        or listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) != 1
    ):
        raise OSError("Windows update listener is invalid.")
    return address


class WindowsUpdateHandoff:
    """One stopped-generation listener offer; original runtime custody stays held.

    This phase does not release locks, retire a supervisor or authorize a new
    server. An uncertain/partial offer cannot be retried against another peer.
    The owning update must separately establish retirement and restart custody.
    """

    def __init__(self, listeners):
        if len(listeners) != 2:
            raise OSError("Windows update listener custody is unavailable.")
        self._listeners = tuple(listeners)
        self._owner = os.getpid()
        self._lock = threading.Lock()
        self._issued, self._closed = False, False

    def perform(self, result):
        # Windows has no exec-style transfer. Keep the old supervisor alive until
        # its separate retirement protocol confirms all replacement custody.
        pass

    def close(self):
        with self._lock:
            self._closed = True  # The supervisor, not this offer, owns originals.

    def exchange(self, channel, payload, result):
        from branespace.app.runtime.web_shell.control import WebShellControlError
        from branespace.app.runtime.web_shell.windows_control import WindowsControlChannel

        request = _windows_listener_request(payload)
        with self._lock:
            if (
                os.name != "nt"
                or self._owner != os.getpid()
                or self._closed
                or self._issued
                or type(channel) is not WindowsControlChannel
                or result.state != "stopped"
                or any(
                    getattr(request, name) != getattr(result, name)
                    for name in ("generation_id", "update_id", "selection_digest")
                )
            ):
                raise WebShellControlError("Windows update listener custody is unavailable.")
            addresses = tuple(_windows_listener(listener) for listener in self._listeners)
            if addresses[0] == addresses[1]:
                raise WebShellControlError("Windows update listeners are not distinct.")
            self._issued = True  # First native duplication may already have succeeded.
            shared = channel.share_listeners(self._listeners)
            if len(shared) != 2 or any(
                type(value) is not bytes or not 0 < len(value) <= 2048 for value in shared
            ):
                raise WebShellControlError("Windows update listener duplication is unavailable.")
            return payload | {
                name: base64.b64encode(value).decode("ascii")
                for name, value in zip(("core", "shell"), shared, strict=True)
            }


class WindowsListenerCustody:
    """Current-thread copies of exact stopped listeners; not runtime authority."""

    def __init__(self, home, listeners, metadata):
        self.home, self._listeners, self.metadata = home, tuple(listeners), metadata
        self._owner = os.getpid(), threading.get_ident()

    def require(self, home):
        if (
            home != self.home
            or self._owner != (os.getpid(), threading.get_ident())
            or len(self._listeners) != 2
        ):
            raise OSError("Windows update listener custody is unavailable.")
        addresses = tuple(_windows_listener(listener) for listener in self._listeners)
        if addresses[0] == addresses[1] or addresses[1][1] != self.metadata.shell_port:
            raise OSError("Windows update listeners differ from the installed origin.")
        return self._listeners

    def close(self):
        listeners, self._listeners = self._listeners, ()
        for listener in listeners:
            listener.close()

    def __enter__(self):
        self.require(self.home)
        return self

    def __exit__(self, *_):
        self.close()


def receive_windows_update_listeners(observation, transfer):
    """Copy listeners once over verified private control while admission is held."""
    from uuid import uuid4

    from branespace.app.runtime.web_shell.control import (
        WebShellControlError,
        _connect_control,
        receive_control_payload,
        send_control_payload,
    )
    from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
    from branespace.bootstrap.storage.runtime import WindowsStorageTransfer

    from .updates import InstanceUpdateObservation

    if (
        os.name != "nt"
        or type(observation) is not InstanceUpdateObservation
        or observation.state != "stopped"
        or type(transfer) is not WindowsStorageTransfer
    ):
        raise WebShellControlError("Windows listener receipt requires the exact stopped update.")
    transfer.require_reserved(observation.home)
    metadata = load_installed_runtime_metadata(observation.home)
    if metadata is None or not metadata.initial_pairing_issued:
        raise WebShellControlError("Windows listener receipt requires the installed origin.")
    request = {
        "schema": WINDOWS_LISTENER_SCHEMA,
        "request_id": str(uuid4()),
        "generation_id": observation.generation_id,
        "update_id": observation.update_id,
        "selection_digest": observation.selection_digest,
    }
    _windows_listener_request(request)
    listeners = []
    try:
        with _connect_control(observation.home, 2.0) as channel:
            send_control_payload(channel, request)
            payload = receive_control_payload(channel)
            if (
                type(payload) is not dict
                or set(payload) != set(request) | {"core", "shell"}
                or any(payload[name] != value for name, value in request.items())
            ):
                raise WebShellControlError("Windows update listener response is invalid.")
            for name in ("core", "shell"):
                value = payload[name]
                if type(value) is not str or not 0 < len(value) <= 2732:
                    raise WebShellControlError("Windows update listener response is invalid.")
                raw = base64.b64decode(value, validate=True)
                if not 0 < len(raw) <= 2048:
                    raise WebShellControlError("Windows update listener response is invalid.")
                listener = socket.fromshare(raw)
                listeners.append(listener)
                listener.set_inheritable(False)
        transfer.require_reserved(observation.home)
        if load_installed_runtime_metadata(observation.home) != metadata:
            raise WebShellControlError("Windows installed origin changed during transfer.")
        custody = WindowsListenerCustody(observation.home, listeners, metadata)
        custody.require(observation.home)
        listeners = []
        return custody
    except (OSError, ValueError) as error:
        raise WebShellControlError("Windows update listener receipt is unavailable.") from error
    finally:
        for listener in listeners:
            listener.close()
