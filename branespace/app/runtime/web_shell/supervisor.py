"""Core-owned process coordination for one exact production Web Shell launch."""

from __future__ import annotations

import argparse
import asyncio
import errno
import fcntl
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
from uuid import RFC_4122, UUID, uuid4

from branespace.app.runtime.web_shell.control import (
    InstalledRuntimeControlListener,
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlResult,
    WebShellCoreControlRequest,
    WebShellCoreControlResult,
    bind_installed_runtime_control,
    receive_control_payload,
    send_control_payload,
)
from branespace.app.runtime.web_shell.protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReadyV2,
    WebShellProtocolError,
    receive_core_ready_v2_frame,
    receive_shell_ready_frame,
    send_core_ready_v2_frame,
    start_parent_death_watcher,
)
from branespace.app.runtime.web_shell.release_custody import (
    MaterializedWebShell,
    VerifiedWebShellRelease,
    WebShellReleaseError,
    materialize_verified_web_shell,
    verify_web_shell_release,
)
from branespace.app.server.application.main import (
    create_server_app,
)
from branespace.app.server.application.web_shell_core_child import (
    SupervisedRuntimeRolloverLatch,
    WebShellCoreChildError,
)
from branespace.app.server.application.web_shell_core_child import (
    serve_web_shell_core_child as _serve_core_child,
)
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingOriginRebindError,
    revoke_browser_bindings_for_origin_rebind,
)
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
    replace_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home

WEB_SHELL_STARTUP_TIMEOUT_SECONDS = 30.0
WEB_SHELL_PROBE_TIMEOUT_SECONDS = 5.0
WEB_SHELL_PROCESS_POLL_SECONDS = 0.1
WEB_SHELL_SHUTDOWN_SECONDS = 3.0
CORE_SHUTDOWN_SECONDS = 210.0
FORCED_PROCESS_EXIT_SECONDS = 2.0
MAX_CHILD_DIAGNOSTIC_TAIL_BYTES = 64 * 1024
MAX_PROBE_BODY_BYTES = 1024 * 1024
WEB_SHELL_RUNTIME_LOCK_FILENAME = "installed-runtime.lock"
WEB_SHELL_CHILD_RESTART_LIMIT = 3
WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS = 60.0

# Private child/supervisor protocol value. Only a supervised Core child that
# armed its runtime-rollover latch may return this exit status.
_CORE_RUNTIME_ROLLOVER_EXIT_CODE = 75

_SHELL_BOOTSTRAP = (
    "import runpy,sys;"
    "root=sys.argv.pop(1);"
    "sys.path.insert(0,root);"
    "runpy.run_path(root+'/server.py',run_name='__main__')"
)


class WebShellLaunchError(RuntimeError):
    """A production Web Shell launch failed without disclosing private material."""


class WebShellRuntimeAlreadyActiveError(WebShellLaunchError):
    """The per-home runtime lock is held by another active supervisor."""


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

    __slots__ = (
        "_children",
        "_closed",
        "_control_listener",
        "_control_thread",
        "_core_listener",
        "_installation_id",
        "_lifecycle_lock",
        "_lock",
        "_materialized",
        "_runtime_lock_descriptor",
        "_runtime_parent",
        "_restart_history",
        "_release",
        "_shell_listener",
        "_shell_origin",
        "_spec",
        "_supervisor_lifetime_id",
        "_shutdown_requested",
    )

    def __init__(
        self,
        *,
        children: list[_Child],
        materialized: MaterializedWebShell,
        runtime_parent: Path,
        core_listener: socket.socket,
        shell_listener: socket.socket,
        runtime_lock_descriptor: int,
        control_listener: InstalledRuntimeControlListener,
        shell_origin: str,
        spec: WebShellLaunchSpec,
        release: VerifiedWebShellRelease,
        installation_id: str,
        supervisor_lifetime_id: str,
    ) -> None:
        self._children = children
        self._materialized = materialized
        self._runtime_parent = runtime_parent
        self._core_listener = core_listener
        self._shell_listener = shell_listener
        self._runtime_lock_descriptor = runtime_lock_descriptor
        self._control_listener = control_listener
        self._shell_origin = shell_origin
        self._spec = spec
        self._release = release
        self._installation_id = installation_id
        self._supervisor_lifetime_id = supervisor_lifetime_id
        self._restart_history: deque[float] = deque()
        self._shutdown_requested = threading.Event()
        self._closed = False
        self._lifecycle_lock = threading.Lock()
        self._lock = threading.Lock()
        self._control_thread = threading.Thread(
            target=self._serve_control,
            name="web-shell-runtime-control",
            daemon=True,
        )
        self._control_thread.start()

    def __repr__(self) -> str:
        return "WebShellSession(processes=<private>, trusted_launch=<not retained>)"

    def __enter__(self) -> WebShellSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()

    def wait(self) -> int:
        try:
            while not self._shutdown_requested.is_set():
                with self._lock:
                    if self._closed:
                        raise WebShellLaunchError("Web Shell session is already closed.")
                    children = list(self._children)
                for child in children:
                    status = child.process.poll()
                    if status is not None:
                        planned_rollover = (
                            child.role == "Core" and status == _CORE_RUNTIME_ROLLOVER_EXIT_CODE
                        )
                        restarted = (
                            self._restart_children_until_ready(
                                exempt_first_attempt_from_budget=True,
                            )
                            if planned_rollover
                            else self._restart_children_until_ready()
                        )
                        if restarted:
                            break
                        return 1
                else:
                    self._shutdown_requested.wait(WEB_SHELL_PROCESS_POLL_SECONDS)
                    continue
            return 0
        except KeyboardInterrupt:
            return 0

    def _restart_children_until_ready(
        self,
        *,
        exempt_first_attempt_from_budget: bool = False,
    ) -> bool:
        restart_budget_plan = (False,) if exempt_first_attempt_from_budget else ()
        restart_budget_plan += (True,) * WEB_SHELL_CHILD_RESTART_LIMIT
        for consume_budget in restart_budget_plan:
            if self._shutdown_requested.is_set():
                return False
            with self._lock:
                if self._closed:
                    return False
            try:
                restarted = self._restart_children(consume_restart_budget=consume_budget)
            except WebShellLaunchError:
                return False
            if restarted:
                return True
            if self._restart_limit_reached():
                return False
        return False

    def _restart_limit_reached(self) -> bool:
        now = time.monotonic()
        floor = now - WEB_SHELL_CHILD_RESTART_WINDOW_SECONDS
        while self._restart_history and self._restart_history[0] <= floor:
            self._restart_history.popleft()
        return len(self._restart_history) >= WEB_SHELL_CHILD_RESTART_LIMIT

    def _restart_children(self, *, consume_restart_budget: bool = True) -> bool:
        with self._lifecycle_lock:
            return self._restart_children_with_custody(
                consume_restart_budget=consume_restart_budget,
            )

    def _restart_children_with_custody(
        self,
        *,
        consume_restart_budget: bool,
    ) -> bool:
        def settle_or_preserve(children: list[_Child]) -> None:
            try:
                _shutdown_children(children)
            except Exception:
                with self._lock:
                    self._children = children
                raise WebShellLaunchError("Web Shell child cleanup is incomplete.") from None
            except BaseException:
                with self._lock:
                    self._children = children
                raise

        if consume_restart_budget:
            if self._restart_limit_reached():
                return False
            self._restart_history.append(time.monotonic())
        with self._lock:
            if self._closed or self._shutdown_requested.is_set():
                return False
            old_children = self._children
            self._children = []
        settle_or_preserve(old_children)
        if self._shutdown_requested.is_set():
            return False

        new_children: list[_Child] = []
        try:
            core_port = self._core_listener.getsockname()[1]
            shell_port = self._shell_listener.getsockname()[1]
            core, core_ready_read = _spawn_core(
                spec=self._spec,
                listener=self._core_listener,
                shell_port=shell_port,
                installation_id=self._installation_id,
                supervisor_lifetime_id=self._supervisor_lifetime_id,
                issue_initial_pairing=False,
                listener_already_active=True,
            )
            new_children.append(core)
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            ready = receive_core_ready_v2_frame(
                core_ready_read,
                shell_origin=self._shell_origin,
                timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
            )
            if (
                ready.core_origin != f"http://127.0.0.1:{core_port}"
                or ready.initial_trusted_launch is not None
            ):
                raise WebShellLaunchError("restarted Core readiness is invalid.")
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            shell, shell_ready_read = _spawn_shell(
                release=self._release,
                materialized=self._materialized,
                listener=self._shell_listener,
                core_origin=ready.core_origin,
                listener_already_active=True,
            )
            new_children.append(shell)
            if self._shutdown_requested.is_set():
                raise WebShellLaunchError("Web Shell restart was cancelled.")
            receive_shell_ready_frame(
                shell_ready_read,
                expected_shell_origin=self._shell_origin,
                timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
            )
            _probe_shell(shell_port)
        except Exception:
            settle_or_preserve(new_children)
            return False
        except BaseException:
            with suppress(BaseException):
                settle_or_preserve(new_children)
            raise
        with self._lock:
            if self._closed or self._shutdown_requested.is_set():
                retain = False
            else:
                self._children = new_children
                retain = True
        if not retain:
            settle_or_preserve(new_children)
        return retain

    def stop(self) -> None:
        self._shutdown_requested.set()
        with self._lifecycle_lock:
            with self._lock:
                if self._closed:
                    return
                self._closed = True
                children = self._children
                self._children = []
                materialized = self._materialized
                runtime_parent = self._runtime_parent
                core_listener = self._core_listener
                shell_listener = self._shell_listener
                runtime_lock_descriptor = self._runtime_lock_descriptor
                control_listener = self._control_listener
                control_thread = self._control_thread
            try:
                control_listener.close()
                control_thread.join(timeout=1.0)
                _shutdown_children(children)
            finally:
                core_listener.close()
                shell_listener.close()
                _close_quietly(runtime_lock_descriptor)
                with suppress(OSError):
                    materialized.close()
                with suppress(OSError):
                    os.chmod(runtime_parent, 0o700)
                    os.rmdir(runtime_parent)

    def _serve_control(self) -> None:
        listener = self._control_listener.socket
        while not self._shutdown_requested.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(2.0)
                try:
                    request = WebShellControlRequest.from_payload(
                        receive_control_payload(connection)
                    )
                    result = self._handle_control(request)
                    send_control_payload(connection, result.to_payload())
                except OSError, WebShellControlError:
                    continue

    def _handle_control(self, request: WebShellControlRequest) -> WebShellControlResult:
        if request.operation in {"open", "status"}:
            return WebShellControlResult(
                request_id=request.request_id,
                operation=request.operation,
                state="ok",
                shell_origin=self._shell_origin,
            )
        if request.operation == "shutdown":
            result = WebShellControlResult(
                request_id=request.request_id,
                operation=request.operation,
                state="ok",
                shell_origin=self._shell_origin,
            )
            self._shutdown_requested.set()
            return result
        core_operation = "pair" if request.operation == "pair" else "revoke_origin"
        try:
            core_result = self._exchange_core_control(
                WebShellCoreControlRequest(
                    request_id=request.request_id,
                    operation=core_operation,
                )
            )
        except WebShellControlError:
            return WebShellControlResult(
                request_id=request.request_id,
                operation=request.operation,
                state="error",
                shell_origin=self._shell_origin,
                error_code="core_unavailable",
            )
        result = WebShellControlResult(
            request_id=request.request_id,
            operation=request.operation,
            state=core_result.state,
            shell_origin=self._shell_origin,
            trusted_launch=core_result.trusted_launch,
            pairing_launch_id=core_result.pairing_launch_id,
            expires_at=core_result.expires_at,
            revoked_binding_count=core_result.revoked_binding_count,
            error_code=core_result.error_code,
        )
        if request.operation == "origin_rebind" and result.state == "ok":
            try:
                installed_runtime = load_installed_runtime_metadata(self._spec.app_home)
                if (
                    installed_runtime is None
                    or installed_runtime.installation_id != self._installation_id
                    or installed_runtime.shell_origin != self._shell_origin
                ):
                    raise InstalledRuntimeMetadataError(
                        "installed runtime identity changed during origin rebind."
                    )
                if installed_runtime.initial_pairing_issued:
                    replace_installed_runtime_metadata(
                        self._spec.app_home,
                        expected=installed_runtime,
                        replacement=installed_runtime.require_initial_pairing(),
                    )
            except OSError, InstalledRuntimeMetadataError:
                return WebShellControlResult(
                    request_id=request.request_id,
                    operation=request.operation,
                    state="error",
                    shell_origin=self._shell_origin,
                    error_code="recovery_marker_unavailable",
                )
            self._shutdown_requested.set()
        return result

    def _exchange_core_control(
        self,
        request: WebShellCoreControlRequest,
    ) -> WebShellCoreControlResult:
        with self._lock:
            core = next(
                (child for child in self._children if child.role == "Core"),
                None,
            )
            if core is None or core.control is None or core.process.poll() is not None:
                raise WebShellControlError("Core control is unavailable.")
            send_control_payload(core.control, request.to_payload())
            result = WebShellCoreControlResult.from_payload(receive_control_payload(core.control))
        if result.request_id != request.request_id or result.operation != request.operation:
            raise WebShellControlError("Core control response is invalid.")
        return result


def launch_web_shell(
    spec: WebShellLaunchSpec,
    *,
    trusted_launch_sink: Callable[[TrustedWebShellLaunch], None],
) -> int:
    """Verify, start, disclose once, and supervise one exact Core/Shell pair."""

    with start_web_shell(spec, trusted_launch_sink=trusted_launch_sink) as session:
        return session.wait()


def wait_for_web_shell_runtime_exit(
    home: Path,
    *,
    timeout_seconds: float = CORE_SHUTDOWN_SECONDS + WEB_SHELL_SHUTDOWN_SECONDS + 5.0,
) -> None:
    if (
        type(timeout_seconds) not in {int, float}
        or isinstance(timeout_seconds, bool)
        or not 0 < timeout_seconds <= 300
    ):
        raise WebShellLaunchError("Web Shell shutdown wait is invalid.")
    deadline = time.monotonic() + float(timeout_seconds)
    while True:
        try:
            descriptor = _acquire_installed_runtime_lock(home)
        except WebShellRuntimeAlreadyActiveError:
            if time.monotonic() >= deadline:
                raise WebShellLaunchError("installed Web Shell shutdown timed out.") from None
            time.sleep(WEB_SHELL_PROCESS_POLL_SECONDS)
            continue
        _close_quietly(descriptor)
        return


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
    runtime_lock_descriptor: int | None = None
    core_listener: socket.socket | None = None
    shell_listener: socket.socket | None = None
    control_listener: InstalledRuntimeControlListener | None = None
    children: list[_Child] = []
    supervisor_lifetime_id = str(uuid4())
    try:
        runtime_lock_descriptor = _acquire_installed_runtime_lock(spec.app_home)
        control_listener = bind_installed_runtime_control(spec.app_home)
        materialized = materialize_verified_web_shell(release, parent=runtime_parent)
        installed_runtime = load_installed_runtime_metadata(spec.app_home)
        if spec.rebind_origin:
            if installed_runtime is None:
                raise WebShellLaunchError("installed Shell origin is unavailable for rebind.")
            if installed_runtime.initial_pairing_issued:
                installed_runtime = replace_installed_runtime_metadata(
                    spec.app_home,
                    expected=installed_runtime,
                    replacement=installed_runtime.require_initial_pairing(),
                )
            revoke_browser_bindings_for_origin_rebind(
                app_home=spec.app_home,
                installation_id=installed_runtime.installation_id,
            )
            shell_listener = _reserve_different_loopback_listener(installed_runtime.shell_port)
            rebound_runtime = installed_runtime.rebind_shell_port(shell_listener.getsockname()[1])
            installed_runtime = replace_installed_runtime_metadata(
                spec.app_home,
                expected=installed_runtime,
                replacement=rebound_runtime,
            )
        elif installed_runtime is None:
            shell_listener = _reserve_loopback_listener()
            shell_port = shell_listener.getsockname()[1]
            installed_runtime = persist_installed_runtime_metadata(
                spec.app_home,
                InstalledRuntimeMetadata.create(shell_port=shell_port),
            )
        else:
            shell_listener = _reserve_loopback_listener(installed_runtime.shell_port)
        core_listener = _reserve_loopback_listener()
        core_port = core_listener.getsockname()[1]
        shell_port = shell_listener.getsockname()[1]
        if shell_port != installed_runtime.shell_port:
            raise WebShellLaunchError("Shell listener differs from installed runtime metadata.")
        shell_origin = installed_runtime.shell_origin

        core, core_ready_read = _spawn_core(
            spec=spec,
            listener=core_listener,
            shell_port=shell_port,
            installation_id=installed_runtime.installation_id,
            supervisor_lifetime_id=supervisor_lifetime_id,
            issue_initial_pairing=not installed_runtime.initial_pairing_issued,
        )
        children.append(core)
        ready = receive_core_ready_v2_frame(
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
        receive_shell_ready_frame(
            shell_ready_read,
            expected_shell_origin=shell_origin,
            timeout_seconds=WEB_SHELL_STARTUP_TIMEOUT_SECONDS,
        )
        _probe_shell(shell_port)
        initial_launch = ready.initial_trusted_launch
        if installed_runtime.initial_pairing_issued:
            if initial_launch is not None:
                raise WebShellLaunchError("unexpected initial trusted launch was issued.")
        else:
            if initial_launch is None:
                raise WebShellLaunchError("initial trusted launch was not issued.")
            try:
                trusted_launch_sink(initial_launch)
            except Exception:
                raise WebShellLaunchError("trusted Web Shell launch disclosure failed.") from None
            installed_runtime = replace_installed_runtime_metadata(
                spec.app_home,
                expected=installed_runtime,
                replacement=installed_runtime.mark_initial_pairing_issued(),
            )
        session = WebShellSession(
            children=children,
            materialized=materialized,
            runtime_parent=runtime_parent,
            core_listener=core_listener,
            shell_listener=shell_listener,
            runtime_lock_descriptor=runtime_lock_descriptor,
            control_listener=control_listener,
            shell_origin=shell_origin,
            spec=spec,
            release=release,
            installation_id=installed_runtime.installation_id,
            supervisor_lifetime_id=supervisor_lifetime_id,
        )
        children = []
        materialized = None
        core_listener = None
        shell_listener = None
        runtime_lock_descriptor = None
        control_listener = None
        return session
    except (
        OSError,
        BrowserBindingOriginRebindError,
        InstalledRuntimeMetadataError,
        WebShellProtocolError,
        WebShellReleaseError,
    ) as exc:
        raise WebShellLaunchError("Web Shell launch failed before trusted disclosure.") from exc
    finally:
        if core_listener is not None:
            core_listener.close()
        if shell_listener is not None:
            shell_listener.close()
        if runtime_lock_descriptor is not None:
            _close_quietly(runtime_lock_descriptor)
        if control_listener is not None:
            control_listener.close()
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
    installation_id: str,
    supervisor_lifetime_id: str,
    issue_initial_pairing: bool,
    listener_already_active: bool = False,
) -> tuple[_Child, int]:
    ready_read, ready_write = _private_pipe()
    parent_death_read, parent_death_write = _private_pipe()
    control_parent, control_child = socket.socketpair()
    control_parent.set_inheritable(False)
    control_child.set_inheritable(False)
    command = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "branespace.app.runtime.web_shell.supervisor",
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
        "--installation-id",
        installation_id,
        "--supervisor-lifetime-id",
        supervisor_lifetime_id,
        "--control-fd",
        str(control_child.fileno()),
    ]
    if issue_initial_pairing:
        command.append("--issue-initial-pairing")
    if listener_already_active:
        command.append("--listener-already-active")
    for root in spec.plugin_source_roots:
        command.extend(("--plugin-source-root", str(root)))
    try:
        process = _popen(
            command,
            pass_fds=(
                listener.fileno(),
                ready_write,
                parent_death_read,
                control_child.fileno(),
            ),
            environment=_core_environment(),
        )
    except BaseException:
        for descriptor in (ready_read, ready_write, parent_death_read, parent_death_write):
            _close_quietly(descriptor)
        control_parent.close()
        control_child.close()
        raise
    _close_quietly(ready_write)
    _close_quietly(parent_death_read)
    control_child.close()
    return _child(
        "Core",
        process,
        parent_death_write,
        control=control_parent,
    ), ready_read


def _spawn_shell(
    *,
    release: VerifiedWebShellRelease,
    materialized: MaterializedWebShell,
    listener: socket.socket,
    core_origin: str,
    listener_already_active: bool = False,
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
    if listener_already_active:
        command.append("--listener-already-active")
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


def _child(
    role: str,
    process: subprocess.Popen[bytes],
    liveness: int,
    *,
    control: socket.socket | None = None,
) -> _Child:
    if process.stdout is None or process.stderr is None:
        raise WebShellLaunchError("child diagnostic custody is unavailable.")
    return _Child(
        role=role,
        process=process,
        parent_liveness_descriptor=liveness,
        output=_BoundedTail(process.stdout),
        errors=_BoundedTail(process.stderr),
        control=control,
    )


def _reserve_loopback_listener(port: int = 0) -> socket.socket:
    if type(port) is not int or not 0 <= port <= 65535:
        raise WebShellLaunchError("reserved loopback port is invalid.")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        listener.bind(("127.0.0.1", port))
        listener.set_inheritable(False)
        address = listener.getsockname()
        if address[0] != "127.0.0.1" or not 1 <= address[1] <= 65535:
            raise WebShellLaunchError("reserved loopback listener is invalid.")
        return listener
    except BaseException:
        listener.close()
        raise


def _reserve_different_loopback_listener(prior_port: int) -> socket.socket:
    if type(prior_port) is not int or not 1 <= prior_port <= 65535:
        raise WebShellLaunchError("prior Shell port is invalid.")
    for _attempt in range(8):
        listener = _reserve_loopback_listener()
        if listener.getsockname()[1] != prior_port:
            return listener
        listener.close()
    raise WebShellLaunchError("a different Shell origin could not be reserved.")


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
        if child.control is not None:
            child.control.close()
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
    if type(spec.rebind_origin) is not bool:
        raise WebShellLaunchError("Web Shell origin-rebind policy is invalid.")


def _core_child_main(argv: list[str] | None = None) -> int:
    args = _parse_core_child_args(argv)
    listener = _adopt_bound_loopback_listener(
        args.listen_fd,
        allow_accepting=args.listener_already_active,
    )
    control = _adopt_core_control_socket(args.control_fd)
    shell_origin = f"http://127.0.0.1:{args.shell_port}"
    core_origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    request_drain_signal = asyncio.Event()
    runtime_rollover_latch = SupervisedRuntimeRolloverLatch()
    ready_sent = False
    control_thread: threading.Thread | None = None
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
            core_port=listener.getsockname()[1],
            plugin_source_roots=tuple(args.plugin_source_root),
            local_shell_authority_handoff_shell_url=f"{shell_origin}/",
            installed_runtime_installation_id=args.installation_id,
            supervisor_lifetime_id=args.supervisor_lifetime_id,
            issue_initial_trusted_shell_launch=args.issue_initial_pairing,
            request_drain_signal=request_drain_signal,
            request_runtime_rollover=runtime_rollover_latch.request,
        )
        launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
        if args.issue_initial_pairing:
            if type(launch_url) is not str:
                raise WebShellCoreChildError("trusted Web Shell launch is unavailable.")
            delattr(app.state, "shell_authority_handoff_launch_url")
            initial_launch = TrustedWebShellLaunch(launch_url)
        else:
            if launch_url is not None:
                raise WebShellCoreChildError("unexpected trusted Web Shell launch was issued.")
            initial_launch = None
        control_thread = _start_core_control_server(control, app=app)

        def publish_ready() -> None:
            nonlocal ready_sent
            send_core_ready_v2_frame(
                args.ready_fd,
                WebShellCoreReadyV2(
                    core_origin=core_origin,
                    initial_trusted_launch=initial_launch,
                ),
            )
            ready_sent = True

        runtime_rollover_completed = _serve_core_child(
            app=app,
            listener=listener,
            request_drain_signal=request_drain_signal,
            publish_ready=publish_ready,
            runtime_rollover_requested=lambda: runtime_rollover_latch.armed,
        )
        return _CORE_RUNTIME_ROLLOVER_EXIT_CODE if runtime_rollover_completed else 0
    finally:
        listener.close()
        control.close()
        if control_thread is not None:
            control_thread.join(timeout=1.0)
        if not ready_sent:
            _close_quietly(args.ready_fd)


def _start_core_control_server(channel: socket.socket, *, app: object) -> threading.Thread:
    def serve() -> None:
        while True:
            try:
                request = WebShellCoreControlRequest.from_payload(receive_control_payload(channel))
            except OSError, WebShellControlError:
                return
            try:
                if request.operation == "pair":
                    issuer = app.state.trusted_shell_launch_issuer
                    issued = issuer.issue_launch()
                    result = WebShellCoreControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="ok",
                        trusted_launch=TrustedWebShellLaunch(issued.url),
                        pairing_launch_id=issued.launch_id,
                        expires_at=issued.expires_at,
                    )
                else:
                    coordinator = app.state.browser_binding_coordinator
                    count = coordinator.revoke_all_active(reason_code="origin_rebound")
                    result = WebShellCoreControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="ok",
                        revoked_binding_count=count,
                    )
            except Exception:
                result = WebShellCoreControlResult(
                    request_id=request.request_id,
                    operation=request.operation,
                    state="error",
                    error_code="operation_unavailable",
                )
            try:
                send_control_payload(channel, result.to_payload())
            except OSError, WebShellControlError:
                return

    thread = threading.Thread(
        target=serve,
        name="web-shell-core-control",
        daemon=True,
    )
    thread.start()
    return thread


def _adopt_core_control_socket(descriptor: int) -> socket.socket:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError("Core control descriptor is invalid.")
    channel: socket.socket | None = None
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISSOCK(status.st_mode):
            raise WebShellCoreChildError("Core control descriptor is not a socket.")
        channel = socket.socket(fileno=descriptor)
        if channel.family != socket.AF_UNIX or channel.type & 0xF != socket.SOCK_STREAM:
            raise WebShellCoreChildError("Core control descriptor is invalid.")
        channel.set_inheritable(False)
        return channel
    except WebShellCoreChildError:
        if channel is not None:
            channel.close()
        raise
    except OSError as exc:
        if channel is not None:
            channel.close()
        raise WebShellCoreChildError("Core control descriptor is unavailable.") from exc


def _adopt_bound_loopback_listener(
    descriptor: int,
    *,
    allow_accepting: bool = False,
) -> socket.socket:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellCoreChildError("Core listener descriptor is invalid.")
    if type(allow_accepting) is not bool:
        raise WebShellCoreChildError("Core listener activation policy is invalid.")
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
        or accepting != allow_accepting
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
    parser.add_argument("--installation-id", required=True)
    parser.add_argument("--supervisor-lifetime-id", required=True)
    parser.add_argument("--control-fd", type=int, required=True)
    parser.add_argument("--issue-initial-pairing", action="store_true")
    parser.add_argument("--listener-already-active", action="store_true")
    args = parser.parse_args(argv)
    if (
        not args.home.is_absolute()
        or not 1 <= args.shell_port <= 65535
        or not _is_canonical_uuid4(args.installation_id)
        or not _is_canonical_uuid4(args.supervisor_lifetime_id)
    ):
        raise WebShellCoreChildError("Core launch arguments are invalid.")
    if any(not root.is_absolute() for root in args.plugin_source_root):
        raise WebShellCoreChildError("Core plugin-source roots are invalid.")
    descriptors = (
        args.listen_fd,
        args.ready_fd,
        args.parent_death_fd,
        args.control_fd,
    )
    if len(set(descriptors)) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles overlap.")
    try:
        identities = {(status.st_dev, status.st_ino) for status in map(os.fstat, descriptors)}
    except OSError as exc:
        raise WebShellCoreChildError("Core inherited descriptor role is unavailable.") from exc
    if len(identities) != len(descriptors):
        raise WebShellCoreChildError("Core inherited descriptor roles alias.")
    return args


def _acquire_installed_runtime_lock(home: Path) -> int:
    if os.name != "posix":
        raise WebShellLaunchError("installed Web Shell runtime locking is unsupported.")
    app_home = ensure_home(home)
    config = app_home / "config"
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        descriptor = os.open(
            config / WEB_SHELL_RUNTIME_LOCK_FILENAME,
            flags,
            0o600,
        )
        os.fchmod(descriptor, 0o600)
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
            or hasattr(os, "getuid")
            and status.st_uid != os.getuid()
        ):
            raise WebShellLaunchError("installed Web Shell runtime lock is invalid.")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WebShellRuntimeAlreadyActiveError(
                "installed Web Shell runtime is already active."
            ) from None
        return descriptor
    except BaseException:
        if "descriptor" in locals():
            _close_quietly(descriptor)
        raise


def _is_canonical_uuid4(value: object) -> bool:
    if type(value) is not str or len(value) != 36:
        return False
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        return False
    return str(parsed) == value and parsed.variant == RFC_4122 and parsed.version == 4


def _close_quietly(descriptor: int) -> None:
    with suppress(OSError):
        os.close(descriptor)


if __name__ == "__main__":
    if sys.argv[1:2] != ["--core-child"]:
        raise SystemExit(2)
    raise SystemExit(_core_child_main(sys.argv[2:]))
