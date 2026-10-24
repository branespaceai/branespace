"""Platform resource handoff after exact Core/Shell update settlement."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import socket
import stat
import threading
import time
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    request_installed_runtime_control,
)

from .application import ApplicationCustodyError, application_child

_LOG = logging.getLogger(__name__)
_LIMIT = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class InstanceUpdateObservation:
    home: Path
    generation_id: str
    update_id: str
    selection_digest: str
    state: str


class InstanceUpdateGroup:
    """One bounded coordination attempt; observations are not durable receipts.

    Mutating methods have a single caller. `inspect` may reconcile an uncertain
    result later without stopping, restarting or replaying any instance action.
    """

    def __init__(self, homes: tuple[Path, ...], *, update_id: str, selection_digest: str):
        if type(homes) is not tuple or not 1 <= len(homes) <= 64:
            raise ValueError("An update requires a bounded running-instance inventory.")
        if any(not isinstance(home, Path) or not home.is_absolute() for home in homes):
            raise ValueError("Update homes must be absolute paths.")
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import private_directory

            # Keep the admitted spelling used by native controls. Windows short
            # names can address the same directory; compare retained file IDs
            # after no-reparse inspection, not independently rewritten paths.
            with ExitStack() as custody:
                identities = tuple(
                    custody.enter_context(private_directory(home)).require().identity
                    for home in homes
                )
        else:
            identities = tuple(home.resolve(strict=True) for home in homes)
            if identities != homes:
                raise ValueError("Update homes must be canonical paths.")
        if len(set(identities)) != len(identities):
            raise ValueError("Update homes must identify distinct directories.")
        # Use the native protocol's exact identity validation, without dispatch.
        WebShellUpdateRequest(
            str(uuid4()), "prepare_update", str(uuid4()), update_id, selection_digest
        )
        self._owner = threading.current_thread()
        self._homes = homes
        self._update_id = update_id
        self._selection_digest = selection_digest
        self._bindings: dict[Path, WebShellUpdateRequest] = {}
        self._states: dict[Path, str] = {}
        self._prepare_sent: set[Path] = set()
        self._cancel_sent: set[Path] = set()
        self._stop_started = False
        self._started = False
        self._state = "uninspected"

    @property
    def state(self) -> str:
        return self._state

    @property
    def observations(self) -> tuple[InstanceUpdateObservation, ...]:
        return tuple(
            InstanceUpdateObservation(
                home,
                request.generation_id,
                request.update_id,
                request.selection_digest,
                self._states[home],
            )
            for home, request in self._bindings.items()
        )

    def _deadline(self, timeout_seconds: float) -> float:
        if threading.current_thread() is not self._owner:
            raise RuntimeError("Update coordination must remain on its owning thread.")
        if (
            type(timeout_seconds) not in {int, float}
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 30
        ):
            raise ValueError("Update observation requires a finite bounded timeout.")
        return time.monotonic() + timeout_seconds

    @staticmethod
    def _request(home: Path, request: WebShellUpdateRequest, deadline: float):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            result = request_installed_runtime_control(
                home, request, timeout_seconds=min(2.0, remaining)
            )
            if type(result) is not WebShellUpdateResult:
                return None
            result.require_response_to(request)
            return result
        except WebShellControlError:
            return None

    def _call(self, home: Path, operation: str, deadline: float):
        request = replace(self._bindings[home], request_id=str(uuid4()), operation=operation)
        result = self._request(home, request, deadline)
        self._states[home] = result.state if result is not None else "unavailable"

    def _refresh(self, deadline: float):
        for home in self._bindings:
            if home in self._prepare_sent:
                self._call(home, "inspect_update", deadline)
                if home in self._cancel_sent and self._states[home] == "unavailable":
                    # A lost preparation may never have been accepted. Only a
                    # current idle observation from the SAME generation proves
                    # there is no remaining hold; a timeout or new owner does not.
                    current = self._request(
                        home, WebShellUpdateRequest(str(uuid4()), "inspect_update"), deadline
                    )
                    if (
                        current is not None
                        and current.state == "idle"
                        and current.generation_id == self._bindings[home].generation_id
                    ):
                        self._states[home] = "idle"

    def _wait(self, expected: set[str], transitional: set[str], deadline: float):
        while self._prepare_sent:
            states = {self._states[home] for home in self._prepare_sent}
            if states <= expected:
                return True
            if not states <= expected | transitional or time.monotonic() >= deadline:
                return False
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
            self._refresh(deadline)
        return True

    def prepare(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._started:
            raise RuntimeError("Reconcile this update with inspection; do not repeat preparation.")
        self._started = True
        # Inspect all generations before acquiring any hold. A stale generation
        # cannot prepare/cancel an unrelated replacement supervisor.
        for home in self._homes:
            current = self._request(
                home, WebShellUpdateRequest(str(uuid4()), "inspect_update"), deadline
            )
            if current is None or current.state != "idle":
                self._state = "postponed"
                return self._state
            self._bindings[home] = WebShellUpdateRequest(
                str(uuid4()),
                "prepare_update",
                current.generation_id,
                self._update_id,
                self._selection_digest,
            )
            self._states[home] = "idle"
        for home in self._homes:
            if time.monotonic() >= deadline:
                break
            # Retain intent before sending, including a lost acknowledgement.
            self._prepare_sent.add(home)
            self._call(home, "prepare_update", deadline)
        if len(self._prepare_sent) == len(self._homes) and self._wait(
            {"ready"}, {"preparing", "unavailable"}, deadline
        ):
            self._state = "ready"
            return self._state
        return self.cancel(timeout_seconds=timeout_seconds)

    def cancel(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._stop_started:
            raise RuntimeError("Shutdown has begun; cancellation cannot reopen this update.")
        for home in self._bindings:
            if home not in self._prepare_sent or home in self._cancel_sent:
                continue
            if self._states[home] in {"cancelled", "postponed"}:
                continue
            if time.monotonic() >= deadline:
                break
            self._cancel_sent.add(home)
            self._call(home, "cancel_update", deadline)
        released = self._wait(
            {"idle", "cancelled", "postponed"}, {"cancelling", "unavailable"}, deadline
        )
        self._state = "postponed" if released else "unavailable"
        return self._state

    def stop(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._stop_started:
            return self.inspect(timeout_seconds=timeout_seconds)
        if self._state != "ready":
            raise RuntimeError("Every running instance must be prepared before shutdown.")
        self._refresh(deadline)
        if any(self._states[home] != "ready" for home in self._homes):
            return self.cancel(timeout_seconds=timeout_seconds)
        # From the first shutdown dispatch onwards, all private custody remains
        # held. A partially stopped group needs reconciliation, never rollback.
        self._stop_started = True
        self._state = "unavailable"
        for home in self._homes:
            if time.monotonic() >= deadline:
                break
            self._call(home, "stop_update", deadline)
        stopped = self._wait({"stopped"}, {"stopping", "unavailable"}, deadline)
        self._state = "stopped" if stopped else "unavailable"
        return self._state

    def inspect(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        self._refresh(deadline)
        states = {self._states[home] for home in self._prepare_sent}
        if self._stop_started:
            self._state = "stopped" if states == {"stopped"} else "unavailable"
        elif self._cancel_sent or self._state == "postponed":
            self._state = (
                "postponed" if states <= {"idle", "cancelled", "postponed"} else "unavailable"
            )
        elif len(self._prepare_sent) == len(self._homes) and states == {"ready"}:
            self._state = "ready"
        else:
            self._state = "unavailable"
        return self._state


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


def prepare_update_handoff(
    *, directory: Path, runtime_gate, storage_gate, listeners, application=None
):
    """Prepare the platform holder before exposing a live session."""
    if os.name == "nt":
        return WindowsUpdateHandoff(listeners[1:], application=application)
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
WINDOWS_RETIREMENT_SCHEMA = "branespace.windows_update_retirement.v1"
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

    def __init__(self, listeners, *, application=None):
        self._application, self._retired = application, False
        if len(listeners) != 2:
            raise OSError("Windows update listener custody is unavailable.")
        self._listeners = tuple(listeners)
        self._owner = os.getpid()
        self._lock = threading.Lock()
        self._issued, self._closed = False, False

    def perform(self, result):
        # Only the joined reservation/listener exchange may request clean exit.
        return self._retired and result.state == "stopped"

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

    def retire(self, channel, payload, result):
        from branespace.app.runtime.web_shell.control import (
            WebShellControlError,
            receive_control_payload,
            send_control_payload,
        )

        from .application import windows_update_reservation

        request = _windows_listener_request(payload | {"schema": WINDOWS_LISTENER_SCHEMA})
        if payload.get("schema") != WINDOWS_RETIREMENT_SCHEMA or self._application is None:
            raise WebShellControlError("Windows update retirement is unavailable.")
        with windows_update_reservation(
            self._application, request.update_id, request.selection_digest
        ):
            copied = self.exchange(channel, payload | {"schema": WINDOWS_LISTENER_SCHEMA}, result)
            send_control_payload(channel, copied | {"schema": WINDOWS_RETIREMENT_SCHEMA})
            if receive_control_payload(channel) != payload | {"phase": "received"}:
                raise WebShellControlError("Windows listener receipt is unconfirmed.")
        # The receiver has imported the listeners and retains admission. A lost
        # final reply is uncertain; it cannot cancel or repeat this retirement.
        self._retired = True
        send_control_payload(channel, payload | {"phase": "retiring"})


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


class WindowsUpdateRetirement:
    """Retained ordinary-owner resources across a one-shot retirement request.

    Store this object before calling retire. Failure after dispatch keeps its
    copies and observation handles; the owning coordinator must retain them for
    reconciliation. Closing is explicit and never completes an update or removes
    its durable hold. There is deliberately no automatic context-manager cleanup.
    """

    def __init__(self, observation, transfer, listeners, channel, stack, wait, request):
        self.observation, self.transfer, self.listeners = observation, transfer, listeners
        self.channel, self.stack, self.wait, self.request = channel, stack, wait, request
        self.state = "received"

    def retire(self, *, deadline):
        from branespace.app.runtime.web_shell.control import (
            WebShellControlError,
            receive_control_payload,
            send_control_payload,
        )
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

        home = self.observation.home
        self.listeners.require(home)
        self.transfer.require_reserved(home)
        if (
            self.state != "received"
            or time.monotonic() >= deadline
            or load_installed_runtime_metadata(home) != self.listeners.metadata
        ):
            raise WebShellControlError("Windows update retirement is unavailable.")
        self.state = "retirement_requested"
        send_control_payload(self.channel, self.request | {"phase": "received"})
        if receive_control_payload(self.channel) != self.request | {"phase": "retiring"}:
            raise WebShellControlError("Windows update retirement is unconfirmed.")
        self.channel.close()
        # The acknowledgement precedes final supervisor cleanup. Observe the
        # retained process within the caller's shared shutdown deadline; a
        # handshake-sized wait must not abandon an otherwise clean exit.
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self.wait(min(30, remaining)):
            raise WebShellControlError("Windows update supervisor has not exited.")
        self.listeners.require(home)
        self.transfer.require_reserved(home)
        self.state = "retired"

    def close(self):
        self.state = "closed"
        try:
            self.stack.close()
        finally:
            self.listeners.close()


def prepare_windows_update_retirement(observation, transfer):
    """Receive exact listeners without yet authorizing the old supervisor exit."""
    from uuid import uuid4

    from branespace.app.runtime.web_shell.control import (
        WebShellControlError,
        _connect_control,
        receive_control_payload,
        send_control_payload,
    )
    from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
    from branespace.bootstrap.storage.runtime import WindowsStorageTransfer

    if (
        os.name != "nt"
        or type(observation) is not InstanceUpdateObservation
        or observation.state != "stopped"
        or type(transfer) is not WindowsStorageTransfer
    ):
        raise WebShellControlError("Windows retirement requires the exact stopped update.")
    transfer.require_reserved(observation.home)
    metadata = load_installed_runtime_metadata(observation.home)
    if metadata is None or not metadata.initial_pairing_issued:
        raise WebShellControlError("Windows retirement requires the installed origin.")
    request = {
        "schema": WINDOWS_RETIREMENT_SCHEMA,
        "request_id": str(uuid4()),
        "generation_id": observation.generation_id,
        "update_id": observation.update_id,
        "selection_digest": observation.selection_digest,
    }
    _windows_listener_request(request | {"schema": WINDOWS_LISTENER_SCHEMA})
    stack, sockets = ExitStack(), []
    try:
        channel = stack.enter_context(_connect_control(observation.home, 2.0))
        wait = stack.enter_context(channel.observe_peer_exit())
        send_control_payload(channel, request)
        value = receive_control_payload(channel)
        if (
            type(value) is not dict
            or set(value) != set(request) | {"core", "shell"}
            or any(value[name] != expected for name, expected in request.items())
        ):
            raise WebShellControlError("Windows update listener response is invalid.")
        for name in ("core", "shell"):
            encoded = value[name]
            if type(encoded) is not str or not 0 < len(encoded) <= 2732:
                raise WebShellControlError("Windows update listener response is invalid.")
            raw = base64.b64decode(encoded, validate=True)
            if not 0 < len(raw) <= 2048:
                raise WebShellControlError("Windows update listener response is invalid.")
            listener = socket.fromshare(raw)
            sockets.append(listener)
            listener.set_inheritable(False)
        transfer.require_reserved(observation.home)
        if load_installed_runtime_metadata(observation.home) != metadata:
            raise WebShellControlError("Windows installed origin changed during transfer.")
        listeners = WindowsListenerCustody(observation.home, sockets, metadata)
        listeners.require(observation.home)
        result = WindowsUpdateRetirement(
            observation, transfer, listeners, channel, stack.pop_all(), wait, request
        )
        sockets = []
        return result
    except (OSError, ValueError) as error:
        raise WebShellControlError("Windows update retirement receipt is unavailable.") from error
    finally:
        stack.close()
        for listener in sockets:
            listener.close()
