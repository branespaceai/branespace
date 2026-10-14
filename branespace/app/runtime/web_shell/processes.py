from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

WEB_SHELL_PROCESS_POLL_SECONDS = 0.1

MAX_CHILD_DIAGNOSTIC_TAIL_BYTES = 64 * 1024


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
) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        command,
        close_fds=True,
        cwd="/",
        env=environment,
        pass_fds=pass_fds,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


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
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


def _close_quietly(descriptor: int) -> None:
    with suppress(OSError):
        os.close(descriptor)
