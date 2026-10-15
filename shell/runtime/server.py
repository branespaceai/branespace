#!/usr/bin/env python3
"""Standalone, standard-library Web Shell asset server and loopback Core proxy."""

from __future__ import annotations

import argparse
import contextlib
import os
import select
import signal
import socket
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType

_RUNTIME_ROOT = Path(__file__).resolve().parent
if str(_RUNTIME_ROOT) not in sys.path:
    sys.path.insert(0, str(_RUNTIME_ROOT))

from _web_shell_artifact import ArtifactError, canonical_json_bytes  # noqa: E402
from _web_shell_http import (  # noqa: E402
    WebShellHTTPServer,
    create_server,
    create_server_from_listener,
)

READY_SCHEMA_ID = "branespace.web_shell_server_ready.v1"
MAX_READY_FRAME_BYTES = 16 * 1024
PARENT_DEATH_POLL_SECONDS = 0.1
PARENT_MONITOR_JOIN_SECONDS = 1.0
_DEFAULT_ARTIFACT_ROOT = _RUNTIME_ROOT


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--listen-fd", type=int)
    parser.add_argument("--ready-fd", type=int)
    parser.add_argument("--parent-death-fd", type=int)
    parser.add_argument("--core-origin", required=True)
    parser.add_argument("--listener-already-active", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
        mode = _execution_mode(args)
        if mode == "supervised":
            return _run_supervised(args)
        return _run_ordinary(args)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("Branespace Web Shell failed.", file=sys.stderr, flush=True)
        return 2


def _execution_mode(args: argparse.Namespace) -> str:
    fd_values = (args.listen_fd, args.ready_fd, args.parent_death_fd)
    supplied = tuple(value is not None for value in fd_values)
    if any(supplied) and not all(supplied):
        _close_declared_role_fds(fd_values)
        raise ArtifactError("Web Shell supervised descriptor set is incomplete")
    if all(supplied):
        values = tuple(int(value) for value in fd_values)
        if (
            args.host is not None
            or args.port is not None
            or args.artifact_root is None
            or not args.artifact_root.is_absolute()
            or any(value < 3 for value in values)
            or len(set(values)) != len(values)
        ):
            _close_declared_role_fds(values)
            raise ArtifactError("Web Shell supervised arguments are invalid")
        return "supervised"
    if args.listener_already_active:
        raise ArtifactError("Web Shell listener activation policy requires supervision")
    if (args.host is None) != (args.port is None) or args.host is None:
        raise ArtifactError("Web Shell host and port must be supplied together")
    return "ordinary"


def _run_ordinary(args: argparse.Namespace) -> int:
    server = create_server(
        artifact_root=_DEFAULT_ARTIFACT_ROOT if args.artifact_root is None else args.artifact_root,
        host=args.host,
        port=args.port,
        core_origin=args.core_origin,
    )
    try:
        _serve(server, announce=True)
    finally:
        server.server_close()
    return 0


def _run_supervised(args: argparse.Namespace) -> int:
    listen_fd: int | None = args.listen_fd
    ready_fd: int | None = args.ready_fd
    parent_death_fd: int | None = args.parent_death_fd
    server: WebShellHTTPServer | None = None
    if os.name == "nt":
        ready_fd, parent_death_fd = _adopt_windows_pipe_roles(listen_fd, ready_fd, parent_death_fd)
    try:
        pipes = (ready_fd, parent_death_fd)
        descriptors = pipes if os.name == "nt" else (listen_fd, *pipes)
        for descriptor in descriptors:
            if descriptor is None:
                raise ArtifactError("Web Shell supervised descriptor is missing")
            os.set_inheritable(descriptor, False)
        role_states = tuple(os.fstat(descriptor) for descriptor in descriptors)
        role_identities = {
            (value.st_dev, value.st_ino, stat.S_IFMT(value.st_mode)) for value in role_states
        }
        if os.name != "nt" and len(role_identities) != 3:
            raise ArtifactError("Web Shell supervised descriptor roles overlap")
        if any(not stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in pipes):
            raise ArtifactError("Web Shell supervision pipe is invalid")
        try:
            listener = socket.socket(fileno=listen_fd)
            listener.set_inheritable(False)
        except OSError as exc:
            raise ArtifactError("Web Shell inherited listener is unavailable") from exc
        listen_fd = None
        server = create_server_from_listener(
            artifact_root=args.artifact_root,
            listener=listener,
            core_origin=args.core_origin,
            allow_activated=args.listener_already_active,
        )
        _write_ready_frame(ready_fd, server)
        _close_fd(ready_fd)
        ready_fd = None
        monitored_parent_death_fd = parent_death_fd
        parent_death_fd = None
        _serve(server, announce=False, parent_death_fd=monitored_parent_death_fd)
    finally:
        if server is not None:
            server.server_close()
        if listen_fd is not None:
            with contextlib.suppress(OSError):
                socket.close(listen_fd)
        _close_fd(ready_fd)
        _close_fd(parent_death_fd)
    return 0


def _adopt_windows_pipe_roles(listener: int, ready: int, death: int) -> tuple[int, int]:
    # This standalone runtime deliberately has no Core package dependency.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    compare = ctypes.WinDLL("kernelbase", use_last_error=True).CompareObjectHandles
    compare.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    compare.restype = wintypes.BOOL
    handles = (listener, ready, death)
    for index, handle in enumerate(handles):
        if type(handle) is not int or not 3 <= handle < (1 << 63):
            raise ArtifactError("Web Shell inherited handle is invalid")
        os.get_handle_inheritable(handle)
        if any(compare(handle, other) for other in handles[:index]):
            raise ArtifactError("Web Shell inherited handle roles alias")
    ready_fd = msvcrt.open_osfhandle(ready, os.O_WRONLY | os.O_BINARY)
    try:
        death_fd = msvcrt.open_osfhandle(death, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        os.close(ready_fd)
        raise
    return ready_fd, death_fd


def _serve(
    server: WebShellHTTPServer,
    *,
    announce: bool,
    parent_death_fd: int | None = None,
) -> None:
    shutdown_started = threading.Event()
    shutdown_lock = threading.Lock()
    monitor_stop = threading.Event()
    monitor: threading.Thread | None = None

    def shutdown_once() -> None:
        with shutdown_lock:
            if shutdown_started.is_set():
                return
            shutdown_started.set()
        server.shutdown()

    def request_shutdown(_number: int, _frame: FrameType | None) -> None:
        threading.Thread(target=shutdown_once, name="web-shell-shutdown", daemon=True).start()

    previous_handlers: dict[int, signal.Handlers] = {}
    try:
        for number in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[number] = signal.getsignal(number)
            signal.signal(number, request_shutdown)
        if parent_death_fd is not None:
            monitor = threading.Thread(
                target=_watch_parent_death,
                args=(parent_death_fd, monitor_stop, shutdown_once),
                name="web-shell-parent-death",
                daemon=True,
            )
            monitor.start()
            parent_death_fd = None
        if announce:
            host, port = server.server_address[:2]
            print(f"Branespace Web Shell: http://{host}:{port}", flush=True)
            print(f"Core proxy: http://{server.core_target.authority}", flush=True)
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        monitor_stop.set()
        for number, handler in previous_handlers.items():
            signal.signal(number, handler)
        if monitor is not None:
            monitor.join(timeout=PARENT_MONITOR_JOIN_SECONDS)
        _close_fd(parent_death_fd)


def _watch_parent_death(
    descriptor: int,
    stop: threading.Event,
    request_shutdown: Callable[[], None],
) -> None:
    try:
        if os.name == "nt":
            try:
                os.set_blocking(descriptor, False)
                while not stop.is_set():
                    try:
                        os.read(descriptor, 1)
                    except BlockingIOError:
                        stop.wait(PARENT_DEATH_POLL_SECONDS)
                        continue
                    request_shutdown()
                    return
            except OSError:
                request_shutdown()
            return
        while not stop.is_set():
            try:
                readable, _, _ = select.select(
                    (descriptor,),
                    (),
                    (),
                    PARENT_DEATH_POLL_SECONDS,
                )
            except OSError:
                request_shutdown()
                return
            if readable:
                with contextlib.suppress(OSError):
                    os.read(descriptor, 1)
                request_shutdown()
                return
    finally:
        _close_fd(descriptor)


def _write_ready_frame(descriptor: int, server: WebShellHTTPServer) -> None:
    host, port = server.server_address[:2]
    if host != "127.0.0.1" or not 1 <= port <= 65535:
        raise ArtifactError("Web Shell activated listener address is invalid")
    payload = canonical_json_bytes(
        {
            "schema_id": READY_SCHEMA_ID,
            "shell_origin": f"http://127.0.0.1:{port}",
        }
    )
    if not payload or len(payload) > MAX_READY_FRAME_BYTES:
        raise ArtifactError("Web Shell ready frame is invalid")
    frame = len(payload).to_bytes(4, byteorder="big") + payload
    if os.name == "nt":
        os.set_blocking(descriptor, False)
        deadline = time.monotonic() + 5
        view = memoryview(frame)
        while view:
            if time.monotonic() >= deadline:
                raise ArtifactError("Web Shell ready frame timed out")
            try:
                written = os.write(descriptor, view)
            except BlockingIOError:
                written = 0
            if written:
                view = view[written:]
            else:
                time.sleep(0.01)
        return
    if len(frame) > os.fpathconf(descriptor, "PC_PIPE_BUF") or os.write(descriptor, frame) != len(
        frame
    ):
        raise ArtifactError("Web Shell ready frame could not be delivered")


def _close_declared_role_fds(values: tuple[int | None, ...]) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        close = ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle
        close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
        seen = set()
        for index, handle in enumerate(values):
            if handle is None or handle < 3 or handle in seen:
                continue
            seen.add(handle)
            if index == 0:
                with contextlib.suppress(OSError):
                    socket.close(handle)
            else:
                close(handle)
        return
    for descriptor in {value for value in values if value is not None and value >= 3}:
        _close_fd(descriptor)


def _close_fd(descriptor: int | None) -> None:
    if descriptor is None:
        return
    with contextlib.suppress(OSError):
        os.close(descriptor)


if __name__ == "__main__":
    raise SystemExit(main())
