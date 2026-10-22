"""Bounded overlapped named-pipe I/O for the installed Windows supervisor.

Unsettled cancellation retains native buffers and handles until process exit.
It disables further pipe I/O instead of freeing memory still owned by Windows.
"""

from __future__ import annotations

import ctypes as c
import math
import os
import threading
import time
from contextlib import contextmanager

from .windows_control_security import I32, PTR, U32, Attributes, WindowsControlSecurity

MAX_TRANSFER = 16 * 1024 + 4
_ERROR = "Windows runtime-control transport is unavailable."
_INVALID = PTR(-1).value
_TERMINAL_ERRORS = frozenset((38, 109, 232, 233, 234, 995))


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", U32),
        ("offset_high", U32),
        ("event", PTR),
    ]


class IOCustody:
    """A process-wide bound on native allocations, including failed cancellation."""

    def __init__(self):
        self.slots = threading.BoundedSemaphore(8)
        self.lock = threading.Lock()
        self.retained_handles: set[int] = set()

    def admit(self):
        with self.lock:
            if self.retained_handles or not self.slots.acquire(blocking=False):
                raise OSError(_ERROR)

    def retain(self, handle):
        with self.lock:
            self.retained_handles.add(handle)

    def is_retained(self, handle):
        with self.lock:
            return handle in self.retained_handles

    def require_healthy(self):
        with self.lock:
            if self.retained_handles:
                raise OSError(_ERROR)


_PROCESS_IO = IOCustody()


def remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise TimeoutError(_ERROR)
    return value


class WindowsControlApi:
    def __init__(self):
        if os.name != "nt" or c.sizeof(PTR) != 8:
            raise OSError(_ERROR)
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        security = c.WinDLL("advapi32", use_last_error=True)
        self.custody = _PROCESS_IO
        self.last_error = c.get_last_error
        num, ov = c.POINTER(U32), c.POINTER(Overlapped)
        signatures = (
            (self.kernel.CloseHandle, [PTR], I32),
            (self.kernel.LocalAlloc, [U32, c.c_size_t], PTR),
            (self.kernel.LocalFree, [PTR], PTR),
            (
                self.kernel.CreateNamedPipeW,
                [c.c_wchar_p, U32, U32, U32, U32, U32, U32, c.POINTER(Attributes)],
                PTR,
            ),
            (self.kernel.CreateFileW, [c.c_wchar_p, U32, U32, PTR, U32, U32, PTR], PTR),
            (self.kernel.ConnectNamedPipe, [PTR, ov], I32),
            (self.kernel.WaitNamedPipeW, [c.c_wchar_p, U32], I32),
            (self.kernel.DisconnectNamedPipe, [PTR], I32),
            (self.kernel.ReadFile, [PTR, PTR, U32, num, ov], I32),
            (self.kernel.WriteFile, [PTR, PTR, U32, num, ov], I32),
            (self.kernel.CreateEventW, [PTR, I32, I32, c.c_wchar_p], PTR),
            (self.kernel.WaitForSingleObject, [PTR, U32], U32),
            (self.kernel.GetOverlappedResult, [PTR, ov, num, I32], I32),
            (self.kernel.CancelIoEx, [PTR, ov], I32),
        )
        for function, args, result in signatures:
            function.argtypes, function.restype = args, result
        self.security = WindowsControlSecurity(self.kernel, security)

    def check_handle(self, handle):
        if not handle or handle == _INVALID:
            raise OSError(self.last_error(), _ERROR)
        return handle

    def server(self, address):
        handle = None
        try:
            with self.security.descriptor() as descriptor:
                handle = self.check_handle(
                    self.kernel.CreateNamedPipeW(
                        address,
                        0x40080003,
                        8,
                        1,
                        MAX_TRANSFER,
                        MAX_TRANSFER,
                        2000,
                        c.byref(descriptor),
                    )
                )  # DUPLEX | OVERLAPPED | FIRST_INSTANCE; REJECT_REMOTE_CLIENTS
            self.security.inspect_descriptor(handle)
            return WindowsPipe(self, handle)
        except BaseException:
            if handle:
                self.close(handle)
            raise

    def client(self, address, *, deadline):
        self.security.require_process_principal()
        while True:
            self.custody.require_healthy()
            remaining(deadline)
            handle = self.kernel.CreateFileW(
                address, 0x120003, 0, None, 3, 0x40100000, None
            )  # READ/WRITE_DATA (no CREATE_INSTANCE), OVERLAPPED, SQOS ANONYMOUS
            if handle and handle != _INVALID:
                break
            error = self.last_error()
            if error != 231:  # ERROR_PIPE_BUSY, before connection or request bytes.
                raise OSError(error, _ERROR)
            milliseconds = max(1, math.ceil(min(30, remaining(deadline)) * 1000))
            if not self.kernel.WaitNamedPipeW(address, milliseconds):
                error = self.last_error()
                if error == 121:  # ERROR_SEM_TIMEOUT
                    raise TimeoutError(_ERROR)
                raise OSError(error, _ERROR)
            # Another client may take the available instance first. Keep the
            # original deadline; never retry descriptor/peer checks or any I/O.
        try:
            remaining(deadline)
            self.security.inspect_descriptor(handle)
            self.security.require_peer(handle, server=False)
            return WindowsPipe(self, handle)
        except BaseException:
            self.close(handle)
            raise

    def close(self, handle):
        if not self.custody.is_retained(handle) and not self.kernel.CloseHandle(handle):
            raise OSError(self.last_error(), _ERROR)

    def _completion(self, handle, overlapped):
        count = U32()
        if self.kernel.GetOverlappedResult(handle, c.byref(overlapped), c.byref(count), False):
            return True, count.value, 0
        error = self.last_error()
        return error in _TERMINAL_ERRORS, count.value, error

    def io(self, handle, operation, value, deadline):
        if operation not in {"connect", "read", "write"}:
            raise ValueError("Unknown pipe operation.")
        size = len(value) if operation == "write" else value if operation == "read" else 0
        if type(size) is not int or not 0 <= size <= MAX_TRANSFER:
            raise ValueError("Invalid pipe transfer size.")
        remaining(deadline)
        self.custody.admit()
        allocation, event, submitted, settled = None, None, False, False
        total = c.sizeof(Overlapped) + size
        try:
            # Native heap memory survives Python object/module teardown if an
            # OS cancellation cannot be confirmed. There is no freeing destructor.
            allocation = self.check_handle(self.kernel.LocalAlloc(0x40, total))
            overlapped = Overlapped.from_address(allocation)
            event = self.check_handle(self.kernel.CreateEventW(None, True, False, None))
            overlapped.event = event
            buffer = allocation + c.sizeof(Overlapped)
            if operation == "write":
                c.memmove(buffer, value, size)
            submitted = True
            if operation == "connect":
                ok = self.kernel.ConnectNamedPipe(handle, c.byref(overlapped))
            else:
                function = self.kernel.ReadFile if operation == "read" else self.kernel.WriteFile
                ok = function(handle, buffer, size, None, c.byref(overlapped))
            error = 0 if ok else self.last_error()
            if error != 997:  # ERROR_IO_PENDING
                settled = True
                if operation == "connect" and error == 535:  # already connected
                    error = 0
                transferred = 0
                if ok and operation != "connect":
                    _, transferred, error = self._completion(handle, overlapped)
            else:
                wait = self.kernel.WaitForSingleObject(event, math.ceil(remaining(deadline) * 1000))
                if wait == 258:
                    raise TimeoutError(_ERROR)
                if wait != 0:
                    raise OSError(_ERROR)
                settled, transferred, error = self._completion(handle, overlapped)
            if operation == "read" and error in {109, 232, 233}:
                return b""
            if not settled or error:
                raise OSError(error, _ERROR)
            if operation == "connect":
                return 0  # byte count is undefined for ConnectNamedPipe
            if not 0 <= transferred <= size:
                raise OSError(_ERROR)
            return c.string_at(buffer, transferred) if operation == "read" else transferred
        finally:
            retained = False
            try:
                if submitted and not settled:
                    try:
                        # CancelIoEx returning is not proof that Windows released
                        # the buffer. Never wait indefinitely or kill the runtime.
                        self.kernel.CancelIoEx(handle, c.byref(overlapped))
                        self.kernel.WaitForSingleObject(event, 1000)
                        settled, _, _ = self._completion(handle, overlapped)
                    finally:
                        if not settled:
                            self.custody.retain(handle)
                            retained = True
            finally:
                if not retained:
                    try:
                        if event:
                            self.close(event)
                    finally:
                        try:
                            if allocation:
                                c.memset(allocation, 0, total)
                                if self.kernel.LocalFree(allocation):
                                    raise OSError(_ERROR)
                        finally:
                            self.custody.slots.release()


class WindowsPipe:
    """Serialize I/O and defer close until the current bounded operation settles."""

    def __init__(self, api, handle):
        self.api, self.handle = api, handle
        self.gate = threading.Lock()
        self.closing = threading.Event()
        self.closed = False

    @contextmanager
    def exclusive(self, deadline):
        if not self.gate.acquire(timeout=remaining(deadline)):
            raise TimeoutError(_ERROR)
        try:
            if self.closing.is_set() or self.closed:
                raise OSError(_ERROR)
            yield
        finally:
            try:
                if self.closing.is_set():
                    self._close()
            finally:
                self.gate.release()

    def io(self, operation, value, deadline):
        with self.exclusive(deadline):
            return self.api.io(self.handle, operation, value, deadline)

    def peer(self, *, server, deadline):
        with self.exclusive(deadline):
            self.api.security.require_peer(self.handle, server=server)

    def disconnect(self):
        with self.exclusive(time.monotonic() + 1):
            if self.api.custody.is_retained(self.handle):
                raise OSError(_ERROR)
            if not self.api.kernel.DisconnectNamedPipe(
                self.handle
            ) and self.api.last_error() not in {233, 536}:
                raise OSError(_ERROR)

    def _close(self):
        if not self.closed:
            self.closed = True
            self.api.close(self.handle)

    def close(self):
        self.closing.set()
        if self.gate.acquire(blocking=False):
            try:
                self._close()
            finally:
                self.gate.release()
