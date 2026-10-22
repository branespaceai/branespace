"""Private-home Windows transport for the existing installed control codec."""

from __future__ import annotations

import hashlib
import threading
import time
from contextlib import ExitStack, contextmanager, suppress

from branespace.bootstrap.windows.custody import private_directory

from .windows_control_io import MAX_TRANSFER, WindowsControlApi

_ERROR = "Windows runtime-control transport is unavailable."


def _address(api, directory, purpose="runtime"):
    volume, identifier = directory.require().identity
    # File identity, not path spelling: case/short-name aliases rendezvous at
    # the same private directory. Retained ancestors prevent replacement.
    if purpose not in {"runtime", "update-resume"}:
        raise OSError(_ERROR)
    prefix = (
        b"branespace-installed-control-v1\0"
        if purpose == "runtime"
        else b"branespace-service-resume-v1\0"
    )
    identity = prefix + api.security.user.encode("ascii")
    identity += b"\0" + volume.to_bytes(8, "big") + identifier
    return "\\\\.\\pipe\\branespace-control-" + hashlib.sha256(identity).hexdigest()


class WindowsControlChannel:
    def __init__(self, pipe, *, deadline, listener=None):
        self.pipe, self.deadline, self.listener = pipe, deadline, listener
        self.closed = False
        self.sent = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def settimeout(self, seconds):
        if type(seconds) not in {int, float} or not 0 < seconds <= 30:
            raise ValueError("Invalid control timeout.")
        self.deadline = time.monotonic() + seconds

    def recv(self, size):
        if self.closed or type(size) is not int or not 0 < size <= MAX_TRANSFER:
            raise OSError(_ERROR)
        return self.pipe.io("read", size, self.deadline)

    def sendall(self, data):
        if self.closed or type(data) is not bytes or not 0 < len(data) <= MAX_TRANSFER:
            raise OSError(_ERROR)
        offset = 0
        while offset < len(data):
            count = self.pipe.io("write", data[offset:], self.deadline)
            if count <= 0:
                raise OSError(_ERROR)
            offset += count
        self.sent = True

    def share_listeners(self, listeners):
        """Duplicate only to this connected OS-verified peer, never a supplied PID.

        Socket duplication leaves originals owned by the supervisor. A partial
        export is uncertain, so the update owner must never replay the offer.
        """
        if (
            self.closed
            or self.listener is None
            or type(listeners) is not tuple
            or len(listeners) != 2
        ):
            raise OSError(_ERROR)
        with (
            self.pipe.exclusive(self.deadline),
            self.pipe.api.security.peer_process(self.pipe.handle, server=True) as pid,
        ):
            shared = tuple(listener.share(pid) for listener in listeners)
            if time.monotonic() >= self.deadline:
                raise TimeoutError(_ERROR)
            return shared

    @contextmanager
    def observe_peer_exit(self):
        """Client-only retained identity, held across a retirement exchange."""
        if self.closed or self.listener is not None:
            raise OSError(_ERROR)
        with self.pipe.api.security.peer_exit(self.pipe.handle) as wait:
            yield wait

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.listener is None:
            self.pipe.close()
            return
        try:
            # DisconnectNamedPipe discards unread output. Wait within this
            # transaction's original deadline for the client to consume its
            # response and close. No unbounded FlushFileBuffers or extra ACK.
            if self.sent:
                with suppress(OSError):
                    self.pipe.io("read", 1, self.deadline)
            try:
                self.pipe.disconnect()
            except OSError:
                self.pipe.close()
        finally:
            self.listener.active.clear()


class WindowsControlListener:
    def __init__(self, home, *, purpose="runtime"):
        self.stack = ExitStack()
        self.closed = threading.Event()
        self.active = threading.Event()
        self.accepting = threading.Lock()
        try:
            api = WindowsControlApi()
            directory = self.stack.enter_context(private_directory(home / "config"))
            self.pipe = api.server(_address(api, directory, purpose))
            self.stack.callback(self.pipe.close)
        except BaseException:
            self.stack.close()
            raise

    @property
    def socket(self):
        return self

    def accept(self):
        if not self.accepting.acquire(blocking=False):
            raise OSError(_ERROR)
        try:
            if self.closed.is_set() or self.active.is_set():
                raise OSError(_ERROR)
            self.pipe.api.custody.require_healthy()
            deadline = time.monotonic() + 0.2
            try:
                self.pipe.io("connect", None, deadline)
                self.pipe.peer(server=True, deadline=deadline)
            except TimeoutError:
                # Cancellation has settled, but a client may have connected at
                # the deadline. Keep it for the next poll and verify its peer
                # then; disconnecting here would discard that new connection.
                raise
            except OSError as exc:
                # Refuse this client without granting it authority or destroying
                # the first server instance. A retained native fault stays closed.
                self.pipe.api.custody.require_healthy()
                self.pipe.disconnect()
                raise TimeoutError(_ERROR) from exc
            self.active.set()
            return WindowsControlChannel(
                self.pipe, deadline=time.monotonic() + 2, listener=self
            ), None
        finally:
            self.accepting.release()

    def close(self):
        if not self.closed.is_set():
            self.closed.set()
            self.stack.close()


@contextmanager
def connect_windows_control(home, timeout, *, purpose="runtime"):
    deadline = time.monotonic() + timeout
    api = WindowsControlApi()
    with private_directory(home / "config") as directory:
        pipe = api.client(_address(api, directory, purpose), deadline=deadline)
        with WindowsControlChannel(pipe, deadline=deadline) as channel:
            yield channel
