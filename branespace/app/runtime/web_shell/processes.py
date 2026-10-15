from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

WEB_SHELL_PROCESS_POLL_SECONDS = 0.1

MAX_CHILD_DIAGNOSTIC_TAIL_BYTES = 64 * 1024
_SPAWN_LOCK = threading.Lock()


class WebShellLaunchError(RuntimeError):
    """A production Web Shell launch failed without disclosing private material."""


class WebShellRuntimeAlreadyActiveError(WebShellLaunchError):
    """The per-home runtime lock is held by another active supervisor."""


class CoreLaunchSpec(Protocol):
    """Coordinates common to installed and development Core children."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class WebShellLaunchSpec:
    compatibility_record_path: Path
    expected_compatibility_record_sha256: str
    compatibility_lock_path: Path
    shell_archive_path: Path
    core_wheel_path: Path
    integration_contract_path: Path
    app_home: Path
    plugin_source_roots: tuple[Path, ...] = ()
    rebind_origin: bool = False
    storage_setup: bool = False


@dataclass(slots=True, repr=False)
class _Child:
    role: str
    process: subprocess.Popen[bytes]
    parent_liveness_descriptor: int
    output: _BoundedTail
    errors: _BoundedTail
    control: socket.socket | None = None

    def __repr__(self) -> str:
        return f"_Child(role={self.role!r}, pid={self.process.pid}, diagnostics=<private>)"


class _BoundedTail:
    """Drain one child pipe while retaining only a bounded private tail."""

    def __init__(
        self,
        stream: object,
        *,
        maximum_bytes: int = MAX_CHILD_DIAGNOSTIC_TAIL_BYTES,
        forward: object | None = None,
    ) -> None:
        if not hasattr(stream, "read") or not 1 <= maximum_bytes <= 1024 * 1024:
            raise WebShellLaunchError("child diagnostic stream is invalid.")
        self._stream = stream
        self._forward = forward
        self._maximum = maximum_bytes
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._drain, name="web-shell-child-output", daemon=True
        )
        self._thread.start()

    def private_tail(self) -> bytes:
        with self._lock:
            return b"".join(self._chunks)

    def join(self, timeout: float = 1.0) -> None:
        self._thread.join(timeout)

    def _drain(self) -> None:
        try:
            while True:
                try:
                    chunk = getattr(self._stream, "read1", self._stream.read)(4096)
                except OSError, ValueError:
                    return
                if not chunk:
                    return
                if self._forward is not None:
                    with suppress(OSError, ValueError, UnicodeError):
                        self._forward.write(chunk.decode("utf-8", errors="replace"))
                        self._forward.flush()
                with self._lock:
                    self._chunks.append(bytes(chunk))
                    self._size += len(chunk)
                    while self._size > self._maximum and self._chunks:
                        excess = self._size - self._maximum
                        first = self._chunks[0]
                        if len(first) <= excess:
                            self._chunks.popleft()
                            self._size -= len(first)
                        else:
                            self._chunks[0] = first[excess:]
                            self._size -= excess
        finally:
            with suppress(OSError):
                self._stream.close()


def _popen(
    command: list[str],
    *,
    pass_fds: tuple[int, ...],
    environment: dict[str, str],
    pass_sockets: tuple[socket.socket, ...] = (),
) -> subprocess.Popen[bytes]:
    if os.name == "nt":
        handles = tuple(_pipe_argument(fd) for fd in pass_fds) + tuple(
            channel.fileno() for channel in pass_sockets
        )
        _require_distinct_windows_handles(handles)
        process = None
        with _SPAWN_LOCK:
            marked: list[int] = []
            try:
                try:
                    for handle in handles:
                        if os.get_handle_inheritable(handle):
                            raise WebShellLaunchError("child handle custody is not private.")
                        os.set_handle_inheritable(handle, True)
                        marked.append(handle)
                    process = subprocess.Popen(
                        command,
                        close_fds=True,
                        startupinfo=subprocess.STARTUPINFO(
                            lpAttributeList={"handle_list": handles}
                        ),
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        cwd=Path(sys.executable).anchor,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                finally:
                    restoration_error = None
                    for handle in marked:
                        try:
                            os.set_handle_inheritable(handle, False)
                        except OSError as exc:
                            restoration_error = exc
                    if restoration_error is not None:
                        raise restoration_error
            except BaseException:
                if process is not None:
                    process.kill()  # The retained Popen handle, never a PID lookup.
                    process.wait(timeout=2)
                    for stream in (process.stdout, process.stderr):
                        if stream is not None:
                            stream.close()
                raise
        return process
    return subprocess.Popen(
        command,
        close_fds=True,
        cwd="/",
        env=environment,
        pass_fds=pass_fds + tuple(channel.fileno() for channel in pass_sockets),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _pipe_argument(descriptor: int) -> int:
    """Windows children receive native handles; POSIX children receive descriptors."""
    if os.name == "nt":
        import msvcrt

        return msvcrt.get_osfhandle(descriptor)
    return descriptor


def _require_distinct_windows_handles(handles: tuple[int, ...]) -> None:
    import ctypes
    from ctypes import wintypes

    compare = ctypes.WinDLL("kernelbase", use_last_error=True).CompareObjectHandles
    compare.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    compare.restype = wintypes.BOOL
    for index, handle in enumerate(handles):
        if type(handle) is not int or not 3 <= handle < (1 << 63):
            raise WebShellLaunchError("child inherited handle is invalid.")
        os.get_handle_inheritable(handle)  # Refuse absent handles before comparison.
        if any(compare(handle, other) for other in handles[:index]):
            raise WebShellLaunchError("child inherited handle roles alias.")


def _adopt_windows_child_pipes(args: argparse.Namespace, *, sockets: tuple[int, ...]) -> None:
    """Take ownership only after validating the complete inherited role set."""
    import msvcrt

    ready, death = args.ready_fd, args.parent_death_fd
    _require_distinct_windows_handles((*sockets, ready, death))
    args.ready_fd = msvcrt.open_osfhandle(ready, os.O_WRONLY | os.O_BINARY)
    try:
        args.parent_death_fd = msvcrt.open_osfhandle(death, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        os.close(args.ready_fd)
        raise
    os.set_inheritable(args.ready_fd, False)
    os.set_inheritable(args.parent_death_fd, False)


def _child(
    role: str,
    process: subprocess.Popen[bytes],
    liveness: int,
    *,
    control: socket.socket | None = None,
    forward_output: bool = False,
) -> _Child:
    if process.stdout is None or process.stderr is None:
        raise WebShellLaunchError("child diagnostic custody is unavailable.")
    import sys

    return _Child(
        role=role,
        process=process,
        parent_liveness_descriptor=liveness,
        output=_BoundedTail(process.stdout, forward=sys.stdout if forward_output else None),
        errors=_BoundedTail(process.stderr, forward=sys.stderr if forward_output else None),
        control=control,
    )


def _private_pipe() -> tuple[int, int]:
    read_descriptor, write_descriptor = os.pipe()
    os.set_inheritable(read_descriptor, False)
    os.set_inheritable(write_descriptor, False)
    return read_descriptor, write_descriptor


def _monitor(children: list[_Child]) -> int:
    try:
        while True:
            for child in children:
                status = child.process.poll()
                if status is not None:
                    return 0 if all(item.process.poll() == 0 for item in children) else 1
            time.sleep(WEB_SHELL_PROCESS_POLL_SECONDS)
    except KeyboardInterrupt:
        return 0


def _core_environment() -> dict[str, str]:
    from branespace.app.runtime.desktop.tls import bundled_tls_environment

    environment = dict(os.environ)
    for name in (
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONINSPECT",
        "PYTHONSTARTUP",
        "PYTHONWARNINGS",
    ):
        environment.pop(name, None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    trust = bundled_tls_environment()
    if trust:
        environment.update(trust)
        environment.pop("SSLKEYLOGFILE", None)
    return environment


def _shell_environment(runtime_root: Path) -> dict[str, str]:
    environment = {
        "HOME": str(runtime_root),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(runtime_root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.name == "nt":
        # The isolated, stdlib-only child still needs the OS DLL search root.
        system_root = os.environ.get("SYSTEMROOT")
        if not system_root or not Path(system_root).is_absolute():
            raise WebShellLaunchError("Windows system directory is unavailable.")
        environment.update(
            SYSTEMROOT=system_root,
            PATH=str(Path(system_root) / "System32"),
            TEMP=str(runtime_root),
            TMP=str(runtime_root),
        )
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


def _close_quietly(descriptor: int) -> None:
    with suppress(OSError):
        os.close(descriptor)
