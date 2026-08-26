"""Core-owned process coordination for one exact production Web Shell launch."""

from __future__ import annotations

import argparse
import asyncio
import errno
import http.client
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any

from branespace.app.runtime.web_shell_protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReady,
    WebShellProtocolError,
    receive_core_ready_frame,
    receive_shell_ready_frame,
    send_core_ready_frame,
    start_parent_death_watcher,
)
from branespace.app.runtime.web_shell_release_custody import (
    MaterializedWebShell,
    VerifiedWebShellRelease,
    WebShellReleaseError,
    materialize_verified_web_shell,
    verify_web_shell_release,
)
from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    create_server_app,
)

WEB_SHELL_STARTUP_TIMEOUT_SECONDS = 30.0
WEB_SHELL_PROBE_TIMEOUT_SECONDS = 5.0
WEB_SHELL_PROCESS_POLL_SECONDS = 0.1
WEB_SHELL_SHUTDOWN_SECONDS = 3.0
CORE_SHUTDOWN_SECONDS = 210.0
FORCED_PROCESS_EXIT_SECONDS = 2.0
MAX_CHILD_DIAGNOSTIC_TAIL_BYTES = 64 * 1024
MAX_PROBE_BODY_BYTES = 1024 * 1024

_SHELL_BOOTSTRAP = (
    "import runpy,sys;"
    "root=sys.argv.pop(1);"
    "sys.path.insert(0,root);"
    "runpy.run_path(root+'/server.py',run_name='__main__')"
)


class WebShellLaunchError(RuntimeError):
    """A production Web Shell launch failed without disclosing private material."""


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


@dataclass(slots=True, repr=False)
class _Child:
    role: str
    process: subprocess.Popen[bytes]
    parent_liveness_descriptor: int
    output: _BoundedTail
    errors: _BoundedTail

    def __repr__(self) -> str:
        return f"_Child(role={self.role!r}, pid={self.process.pid}, diagnostics=<private>)"


class _BoundedTail:
    """Drain one child pipe while retaining only a bounded private tail."""

    def __init__(
        self, stream: object, *, maximum_bytes: int = MAX_CHILD_DIAGNOSTIC_TAIL_BYTES
    ) -> None:
        if not hasattr(stream, "read") or not 1 <= maximum_bytes <= 1024 * 1024:
            raise WebShellLaunchError("child diagnostic stream is invalid.")
        self._stream = stream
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
                    chunk = self._stream.read(4096)
                except OSError, ValueError:
                    return
                if not chunk:
                    return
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


class WebShellSession:
    """Context-managed custody of one started Core/Shell process pair."""

    __slots__ = ("_children", "_closed", "_lock", "_materialized", "_runtime_parent")

    def __init__(
        self,
        *,
        children: list[_Child],
        materialized: MaterializedWebShell,
        runtime_parent: Path,
    ) -> None:
        self._children = children
        self._materialized = materialized
        self._runtime_parent = runtime_parent
        self._closed = False
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return "WebShellSession(processes=<private>, trusted_launch=<not retained>)"

    def __enter__(self) -> WebShellSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()

    def wait(self) -> int:
        with self._lock:
            if self._closed:
                raise WebShellLaunchError("Web Shell session is already closed.")
            children = list(self._children)
        return _monitor(children)

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            children = self._children
            self._children = []
            materialized = self._materialized
            runtime_parent = self._runtime_parent
        try:
            _shutdown_children(children)
        finally:
            with suppress(OSError):
                materialized.close()
            with suppress(OSError):
                os.chmod(runtime_parent, 0o700)
                os.rmdir(runtime_parent)


def launch_web_shell(
    spec: WebShellLaunchSpec,
    *,
    trusted_launch_sink: Callable[[TrustedWebShellLaunch], None],
) -> int:
    """Verify, start, disclose once, and supervise one exact Core/Shell pair."""

    with start_web_shell(spec, trusted_launch_sink=trusted_launch_sink) as session:
        return session.wait()


def start_web_shell(
    spec: WebShellLaunchSpec,
    *,
    trusted_launch_sink: Callable[[TrustedWebShellLaunch], None],
) -> WebShellSession:
    """Start one verified pair and return explicit, idempotent stop custody."""

    if type(spec) is not WebShellLaunchSpec or not callable(trusted_launch_sink):
        raise WebShellLaunchError("Web Shell launch configuration is invalid.")
    _validate_launch_spec(spec)
    try:
        release = verify_web_shell_release(
            compatibility_record_path=spec.compatibility_record_path,
            expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            compatibility_lock_path=spec.compatibility_lock_path,
            shell_archive_path=spec.shell_archive_path,
            core_wheel_path=spec.core_wheel_path,
            integration_contract_path=spec.integration_contract_path,
        )
    except WebShellReleaseError as exc:
        raise WebShellLaunchError("Web Shell release verification failed.") from exc

    runtime_parent = Path(tempfile.mkdtemp(prefix="branespace-web-shell-"))
    os.chmod(runtime_parent, 0o700)
    materialized: MaterializedWebShell | None = None
    core_listener: socket.socket | None = None
    shell_listener: socket.socket | None = None
    children: list[_Child] = []
    try:
        materialized = materialize_verified_web_shell(release, parent=runtime_parent)
        core_listener = _reserve_loopback_listener()
        shell_listener = _reserve_loopback_listener()
        core_port = core_listener.getsockname()[1]
        shell_port = shell_listener.getsockname()[1]
        shell_origin = f"http://127.0.0.1:{shell_port}"

        core, core_ready_read = _spawn_core(
            spec=spec,
            listener=core_listener,
            shell_port=shell_port,
        )
        children.append(core)
        core_listener.close()
        core_listener = None
        ready = receive_core_ready_frame(
            core_ready_read,
            shell_origin=shell_origin,
            timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
        )
        expected_core_origin = f"http://127.0.0.1:{core_port}"
        if ready.core_origin != expected_core_origin:
            raise WebShellLaunchError("Core ready origin differs from its reserved listener.")

        shell, shell_ready_read = _spawn_shell(
            release=release,
            materialized=materialized,
            listener=shell_listener,
            core_origin=ready.core_origin,
        )
        children.append(shell)
        shell_listener.close()
        shell_listener = None
        receive_shell_ready_frame(
            shell_ready_read,
            expected_shell_origin=shell_origin,
            timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
        )
        _probe_shell(shell_port)
        try:
            trusted_launch_sink(ready.trusted_launch)
        except Exception:
            raise WebShellLaunchError("trusted Web Shell launch disclosure failed.") from None
        session = WebShellSession(
            children=children,
            materialized=materialized,
            runtime_parent=runtime_parent,
        )
        children = []
        materialized = None
        return session
    except (OSError, WebShellProtocolError, WebShellReleaseError) as exc:
        raise WebShellLaunchError("Web Shell launch failed before trusted disclosure.") from exc
    finally:
        if core_listener is not None:
            core_listener.close()
        if shell_listener is not None:
            shell_listener.close()
        _shutdown_children(children)
        if materialized is not None:
            with suppress(OSError):
                materialized.close()
        with suppress(OSError):
            os.chmod(runtime_parent, 0o700)
            os.rmdir(runtime_parent)


def _spawn_core(
    *,
    spec: WebShellLaunchSpec,
    listener: socket.socket,
    shell_port: int,
) -> tuple[_Child, int]:
    ready_read, ready_write = _private_pipe()
    parent_death_read, parent_death_write = _private_pipe()
    command = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "branespace.app.runtime.web_shell_supervisor",
        "--core-child",
        "--home",
        str(spec.app_home),
        "--listen-fd",
        str(listener.fileno()),
        "--ready-fd",
        str(ready_write),
        "--parent-death-fd",
        str(parent_death_read),
        "--shell-port",
        str(shell_port),
    ]
    for root in spec.plugin_source_roots:
        command.extend(("--plugin-source-root", str(root)))
    try:
        process = _popen(
            command,
            pass_fds=(listener.fileno(), ready_write, parent_death_read),
            environment=_core_environment(),
        )
    except BaseException:
        for descriptor in (ready_read, ready_write, parent_death_read, parent_death_write):
            _close_quietly(descriptor)
        raise
    _close_quietly(ready_write)
    _close_quietly(parent_death_read)
    return _child("Core", process, parent_death_write), ready_read


def _spawn_shell(
    *,
    release: VerifiedWebShellRelease,
    materialized: MaterializedWebShell,
    listener: socket.socket,
    core_origin: str,
) -> tuple[_Child, int]:
    ready_read, ready_write = _private_pipe()
    parent_death_read, parent_death_write = _private_pipe()
    command = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-c",
        _SHELL_BOOTSTRAP,
        str(materialized.root),
        "--artifact-root",
        str(materialized.root),
        "--listen-fd",
        str(listener.fileno()),
        "--ready-fd",
        str(ready_write),
        "--parent-death-fd",
        str(parent_death_read),
        "--core-origin",
        core_origin,
    ]
    try:
        process = _popen(
            command,
            pass_fds=(listener.fileno(), ready_write, parent_death_read),
            environment=_shell_environment(materialized.root),
        )
    except BaseException:
        for descriptor in (ready_read, ready_write, parent_death_read, parent_death_write):
            _close_quietly(descriptor)
        raise
    _close_quietly(ready_write)
    _close_quietly(parent_death_read)
    del release  # The child receives only the verified materialization and exact coordinates.
    return _child("Shell", process, parent_death_write), ready_read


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


def _child(role: str, process: subprocess.Popen[bytes], liveness: int) -> _Child:
    if process.stdout is None or process.stderr is None:
        raise WebShellLaunchError("child diagnostic custody is unavailable.")
    return _Child(
        role=role,
        process=process,
        parent_liveness_descriptor=liveness,
        output=_BoundedTail(process.stdout),
        errors=_BoundedTail(process.stderr),
    )


def _reserve_loopback_listener() -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        listener.bind(("127.0.0.1", 0))
        listener.set_inheritable(False)
        address = listener.getsockname()
        if address[0] != "127.0.0.1" or not 1 <= address[1] <= 65535:
            raise WebShellLaunchError("reserved loopback listener is invalid.")
        return listener
    except BaseException:
        listener.close()
        raise


def _private_pipe() -> tuple[int, int]:
    read_descriptor, write_descriptor = os.pipe()
    os.set_inheritable(read_descriptor, False)
    os.set_inheritable(write_descriptor, False)
    return read_descriptor, write_descriptor


def _probe_shell(port: int) -> None:
    deadline = time.monotonic() + WEB_SHELL_STARTUP_TIMEOUT_SECONDS
    for target in ("/", "/api/v1/status"):
        while True:
            connection = http.client.HTTPConnection(
                "127.0.0.1",
                port,
                timeout=WEB_SHELL_PROBE_TIMEOUT_SECONDS,
            )
            try:
                connection.request(
                    "GET",
                    target,
                    headers={"Host": f"127.0.0.1:{port}"},
                )
                response = connection.getresponse()
                body = response.read(MAX_PROBE_BODY_BYTES + 1)
                if response.status == 200 and len(body) <= MAX_PROBE_BODY_BYTES:
                    break
            except ConnectionError, OSError, TimeoutError, http.client.HTTPException:
                pass
            finally:
                connection.close()
            if time.monotonic() >= deadline:
                raise WebShellLaunchError("Web Shell readiness probe failed.")
            time.sleep(WEB_SHELL_PROCESS_POLL_SECONDS)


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


def _shutdown_children(children: list[_Child]) -> None:
    by_role = {child.role: child for child in children}
    ordered = [by_role[role] for role in ("Shell", "Core") if role in by_role]
    for child in ordered:
        _close_quietly(child.parent_liveness_descriptor)
    failure: BaseException | None = None
    for child in ordered:
        grace = CORE_SHUTDOWN_SECONDS if child.role == "Core" else WEB_SHELL_SHUTDOWN_SECONDS
        try:
            _settle_child(child, grace_seconds=grace)
        except BaseException as exc:
            if failure is None:
                failure = exc
    for child in ordered:
        child.output.join()
        child.errors.join()
    if failure is not None:
        raise failure


def _settle_child(child: _Child, *, grace_seconds: float) -> None:
    process = child.process
    if process.poll() is not None:
        return
    _signal_group(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=grace_seconds)
        return
    except subprocess.TimeoutExpired:
        pass
    _signal_group(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=FORCED_PROCESS_EXIT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise WebShellLaunchError(f"{child.role} process cleanup is incomplete.") from exc


def _signal_group(pid: int, signal_number: int) -> None:
    with suppress(ProcessLookupError):
        os.killpg(pid, signal_number)


def _core_environment() -> dict[str, str]:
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


def _validate_launch_spec(spec: WebShellLaunchSpec) -> None:
    path_values = (
        spec.compatibility_record_path,
        spec.compatibility_lock_path,
        spec.shell_archive_path,
        spec.core_wheel_path,
        spec.integration_contract_path,
        spec.app_home,
        *spec.plugin_source_roots,
    )
    if any(
        not isinstance(path, Path)
        or not path.is_absolute()
        or path != Path(os.path.normpath(path))
        or path.parent == path
        for path in path_values
    ):
        raise WebShellLaunchError("Web Shell launch paths must be absolute.")


class WebShellCoreChildError(RuntimeError):
    """The private supervised Core child could not start safely."""


def _core_child_main(argv: list[str] | None = None) -> int:
    args = _parse_core_child_args(argv)
    listener = _adopt_bound_loopback_listener(args.listen_fd)
    shell_origin = f"http://127.0.0.1:{args.shell_port}"
    core_origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    request_drain_signal = asyncio.Event()
    ready_sent = False
    try:
        _require_supervision_pipe(args.ready_fd, label="Core ready")
        _require_supervision_pipe(args.parent_death_fd, label="Core parent-death")
        start_parent_death_watcher(
            args.parent_death_fd,
            request_shutdown=lambda: os.kill(os.getpid(), signal.SIGTERM),
            thread_name="web-shell-core-parent-death",
        )
        app = create_server_app(
            app_home=args.home,
            plugin_source_roots=tuple(args.plugin_source_root),
            local_shell_authority_handoff_shell_url=f"{shell_origin}/",
            request_drain_signal=request_drain_signal,
        )
        launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
        if type(launch_url) is not str:
            raise WebShellCoreChildError("trusted Web Shell launch is unavailable.")
        delattr(app.state, "shell_authority_handoff_launch_url")

        def publish_ready() -> None:
            nonlocal ready_sent
            send_core_ready_frame(
                args.ready_fd,
                WebShellCoreReady(
                    core_origin=core_origin,
                    trusted_launch=TrustedWebShellLaunch(launch_url),
                ),
            )
            ready_sent = True

        _serve_core_child(
            app=app,
            listener=listener,
            request_drain_signal=request_drain_signal,
            publish_ready=publish_ready,
        )
        return 0
    finally:
        listener.close()
        if not ready_sent:
            _close_quietly(args.ready_fd)


def _serve_core_child(
    *,
    app: Any,
    listener: socket.socket,
    request_drain_signal: asyncio.Event,
    publish_ready: Any,
) -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise WebShellCoreChildError("Branespace server dependencies are unavailable.") from exc

    class ReadyServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                publish_ready()

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            request_drain_signal.set()
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        app,
        access_log=False,
        host="127.0.0.1",
        port=listener.getsockname()[1],
        timeout_graceful_shutdown=SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    )
    server = ReadyServer(config=config)
    server.run(sockets=[listener])
    if not server.started:
        raise WebShellCoreChildError("Branespace Core listener did not start.")


def _adopt_bound_loopback_listener(descriptor: int) -> socket.socket:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError("Core listener descriptor is invalid.")
    listener: socket.socket | None = None
    try:
        listener = socket.socket(fileno=descriptor)
        family = listener.family
        kind = listener.type & 0xF
        address = listener.getsockname()
        accepting = _listener_is_accepting(listener)
    except OSError as exc:
        if listener is not None:
            listener.close()
        raise WebShellCoreChildError("Core listener descriptor is unavailable.") from exc
    assert listener is not None
    if (
        family != socket.AF_INET
        or kind != socket.SOCK_STREAM
        or type(address) is not tuple
        or len(address) < 2
        or address[0] != "127.0.0.1"
        or type(address[1]) is not int
        or not 1 <= address[1] <= 65535
        or accepting
    ):
        listener.close()
        raise WebShellCoreChildError(
            "Core listener descriptor is not an exact bound loopback socket."
        )
    listener.set_inheritable(False)
    return listener


def _listener_is_accepting(listener: socket.socket) -> bool:
    try:
        return listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) != 0
    except OSError as exc:
        if exc.errno not in {errno.EINVAL, errno.ENOPROTOOPT}:
            raise
    previous_timeout = listener.gettimeout()
    try:
        listener.setblocking(False)
        try:
            accepted, _ = listener.accept()
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in {errno.EINVAL, errno.ENOTCONN, errno.EOPNOTSUPP}:
                return False
            raise
        else:
            accepted.close()
            return True
    finally:
        listener.settimeout(previous_timeout)


def _require_supervision_pipe(descriptor: int, *, label: str) -> None:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError(f"{label} descriptor is invalid.")
    try:
        status = os.fstat(descriptor)
        os.set_inheritable(descriptor, False)
    except OSError as exc:
        raise WebShellCoreChildError(f"{label} descriptor is unavailable.") from exc
    if not stat.S_ISFIFO(status.st_mode):
        raise WebShellCoreChildError(f"{label} descriptor is not a supervision pipe.")


def _parse_core_child_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--plugin-source-root", type=Path, action="append", default=[])
    parser.add_argument("--listen-fd", type=int, required=True)
    parser.add_argument("--ready-fd", type=int, required=True)
    parser.add_argument("--parent-death-fd", type=int, required=True)
    parser.add_argument("--shell-port", type=int, required=True)
    args = parser.parse_args(argv)
    if not args.home.is_absolute() or not 1 <= args.shell_port <= 65535:
        raise WebShellCoreChildError("Core launch arguments are invalid.")
    if any(not root.is_absolute() for root in args.plugin_source_root):
        raise WebShellCoreChildError("Core plugin-source roots are invalid.")
    descriptors = (args.listen_fd, args.ready_fd, args.parent_death_fd)
    if len(set(descriptors)) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles overlap.")
    try:
        identities = {(status.st_dev, status.st_ino) for status in map(os.fstat, descriptors)}
    except OSError as exc:
        raise WebShellCoreChildError("Core inherited descriptor role is unavailable.") from exc
    if len(identities) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles alias.")
    return args


def _close_quietly(descriptor: int) -> None:
    with suppress(OSError):
        os.close(descriptor)


if __name__ == "__main__":
    if sys.argv[1:2] != ["--core-child"]:
        raise SystemExit(2)
    raise SystemExit(_core_child_main(sys.argv[2:]))
