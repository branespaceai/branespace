from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from branespace.app.runtime.custody.application import application_child, windows_application_child

from .control import WebShellControlError, WebShellUpdateResult

if TYPE_CHECKING:
    from .release_custody import MaterializedWebShell, VerifiedWebShellRelease


_SHELL_BOOTSTRAP = (
    "import runpy,sys;"
    "root=sys.argv.pop(1);"
    "sys.path.insert(0,root);"
    "runpy.run_path(root+'/server.py',run_name='__main__')"
)


WEB_SHELL_PROCESS_POLL_SECONDS = 0.1
CORE_UPDATE_STOP_EXIT_CODE = 77
CORE_SHUTDOWN_SECONDS = 210.0
WEB_SHELL_SHUTDOWN_SECONDS = 3.0
FORCED_PROCESS_EXIT_SECONDS = 2.0

MAX_CHILD_DIAGNOSTIC_TAIL_BYTES = 64 * 1024
_SPAWN_LOCK = threading.Lock()


class WebShellLaunchError(RuntimeError):
    """A production Web Shell launch failed without disclosing private material."""


class WebShellRuntimeAlreadyActiveError(WebShellLaunchError):
    """The per-home runtime lock is held by another active supervisor."""


class WebShellOriginInUseError(WebShellLaunchError):
    """The saved installed Shell loopback port is already bound by another process."""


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

    def require_valid(self) -> None:
        path_values = (
            self.compatibility_record_path,
            self.compatibility_lock_path,
            self.shell_archive_path,
            self.core_wheel_path,
            self.integration_contract_path,
            self.app_home,
            *self.plugin_source_roots,
        )
        if any(
            not isinstance(path, Path)
            or not path.is_absolute()
            or path != Path(os.path.normpath(path))
            or path.parent == path
            for path in path_values
        ):
            raise WebShellLaunchError("Web Shell launch paths must be absolute.")
        if type(self.rebind_origin) is not bool or type(self.storage_setup) is not bool:
            raise WebShellLaunchError("Web Shell origin-rebind policy is invalid.")


@dataclass(slots=True, repr=False)
class _Child:
    role: str
    process: subprocess.Popen[bytes]
    parent_liveness_descriptor: int
    output: _BoundedTail
    errors: _BoundedTail
    control: socket.socket | None = None
    record_preparation: socket.socket | None = None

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


def _reap_unregistered(process: subprocess.Popen[bytes], grace: float = 0) -> None:
    """Startup failed before a supervisor could take the retained child."""
    try:
        if grace:
            try:
                process.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                pass
        # Only the retained process, never a PID lookup. An unsuccessful
        # termination request does not establish that the child has exited.
        with suppress(OSError):
            process.kill()
        process.wait()
    finally:
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                with suppress(OSError):
                    stream.close()


def _popen(
    command: list[str],
    *,
    pass_fds: tuple[int, ...],
    environment: dict[str, str],
    pass_sockets: tuple[socket.socket, ...] = (),
    rollback: ExitStack | None = None,
) -> subprocess.Popen[bytes]:
    if os.name == "nt":
        handles = tuple(_pipe_argument(fd) for fd in pass_fds) + tuple(
            channel.fileno() for channel in pass_sockets
        )
        _require_distinct_windows_handles(handles)
        process = None
        try:
            with windows_application_child(environment) as (child_environment, leases), _SPAWN_LOCK:
                if (
                    sys.prefix != sys.base_prefix
                    and os.path.normcase(command[0]) == os.path.normcase(sys.executable)
                    and os.path.normcase(sys.executable) != os.path.normcase(sys._base_executable)
                ):
                    # A Windows venv redirector retains the ready-pipe writer while
                    # its child serves. Use CPython's multiprocessing convention
                    # to start the real interpreter in the same virtual environment.
                    command = [sys._base_executable, *command[1:]]
                    child_environment["__PYVENV_LAUNCHER__"] = sys.executable
                marked: list[int] = []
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
                            lpAttributeList={"handle_list": (*handles, *leases)}
                        ),
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        cwd=Path(sys.executable).anchor,
                        env=child_environment,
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
                if rollback is None:
                    _reap_unregistered(process)
                else:
                    # The caller closes the parent-liveness writer first.
                    rollback.callback(_reap_unregistered, process)
            raise
        return process
    return subprocess.Popen(
        command,
        close_fds=True,
        cwd="/",
        **application_child(
            environment,
            descriptors=pass_fds + tuple(channel.fileno() for channel in pass_sockets),
        ),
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
    record_preparation: socket.socket | None = None,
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
        record_preparation=record_preparation,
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


def _shutdown_children(children: list[_Child]) -> None:
    by_role = {child.role: child for child in children}
    ordered = [by_role[role] for role in ("Shell", "Core") if role in by_role]
    for child in ordered:
        descriptor, child.parent_liveness_descriptor = child.parent_liveness_descriptor, -1
        _close_quietly(descriptor)
        channel, child.control = child.control, None
        if channel is not None:
            with suppress(OSError):
                channel.close()
        preparation, child.record_preparation = child.record_preparation, None
        if preparation is not None:
            with suppress(OSError):
                preparation.close()
    failure: BaseException | None = None
    for child in ordered:
        grace = CORE_SHUTDOWN_SECONDS if child.role == "Core" else WEB_SHELL_SHUTDOWN_SECONDS
        try:
            _settle_child(child, grace_seconds=grace)
        except BaseException as exc:
            if failure is None:
                failure = exc
    for child in ordered:
        if child.process.poll() is not None:
            child.output.join()
            child.errors.join()
        elif failure is None:
            failure = WebShellLaunchError("Web Shell child settlement is incomplete.")
    if failure is not None:
        raise failure


def _settle_child(child: _Child, *, grace_seconds: float) -> None:
    process = child.process
    if process.poll() is not None:
        return
    if os.name != "nt":
        _signal_group(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=grace_seconds)
        return
    except subprocess.TimeoutExpired:
        pass
    if os.name == "nt":
        # Parent-liveness EOF requested graceful exit. Escalate only against
        # this retained child handle after the existing settlement deadline.
        process.kill()
    else:
        _signal_group(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=FORCED_PROCESS_EXIT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise WebShellLaunchError(f"{child.role} process cleanup is incomplete.") from exc


def _signal_group(pid: int, signal_number: int) -> None:
    with suppress(ProcessLookupError):
        os.killpg(pid, signal_number)


class PreparedUpdateShutdown:
    """Retain one exact update and its child handles through observed exit.

    This is process settlement only. The live supervisor retains its home and
    storage custody; no installer intent or file-replacement authority is issued.
    """

    def __init__(self, request, children):
        by_role = {child.role: child for child in children}
        if len(children) != 2 or set(by_role) != {"Core", "Shell"}:
            raise WebShellControlError("Update child custody is unavailable.")
        if any(child.process.poll() is not None for child in children):
            raise WebShellControlError("Update child custody changed.")
        self.request = request
        self.core, self.shell = by_role["Core"], by_role["Shell"]
        self._lock = threading.Lock()
        self._acknowledged = self._shell_requested = self._failed = False

    def acknowledge(self, result):
        result.require_response_to(self.request)
        with self._lock:
            self._acknowledged = result.state == "stopping"

    def result(self, request=None):
        request = self.request if request is None else request
        with self._lock:
            matching = not request.update_id or (
                request.generation_id == self.request.generation_id
                and request.update_id == self.request.update_id
                and request.selection_digest == self.request.selection_digest
            )
            if not matching or request.operation == "cancel_update":
                return WebShellUpdateResult.for_request(request, state="unavailable")
            state = self._observe()
            return WebShellUpdateResult(
                request.request_id,
                request.operation,
                self.request.generation_id,
                self.request.update_id,
                self.request.selection_digest,
                state,
            )

    def _observe(self):
        if self._failed:
            return "unavailable"
        code = self.core.process.poll()
        if code is None:
            return "stopping" if self._acknowledged else "unavailable"
        if code != CORE_UPDATE_STOP_EXIT_CODE:
            self._failed = True
            return "unavailable"
        if not self._shell_requested:
            if self.shell.process.poll() is not None:
                self._failed = True
                return "unavailable"
            descriptor = self.shell.parent_liveness_descriptor
            self.shell.parent_liveness_descriptor = -1
            try:
                os.close(descriptor)
            except OSError:
                self._failed = True
                return "unavailable"
            self._shell_requested = True
        code = self.shell.process.poll()
        if code is None:
            return "stopping"
        if code != 0:
            self._failed = True
            return "unavailable"
        return "stopped"


def _listener_for_child(listener: socket.socket, already_active: bool) -> bool:
    if os.name == "nt":
        # Winsock may retain per-process listening metadata for inherited
        # handles. If only the child calls listen(), the parent's SO_ACCEPTCONN
        # remains zero even after that child exits. Activate in the retaining
        # process before inheritance so retirement and later duplication inspect
        # the same listening state. Existing loopback/exclusive custody remains.
        listener.listen(socket.SOMAXCONN)
        return True
    return already_active


def _spawn_supervised(
    role,
    command,
    *,
    listener,
    ready,
    liveness,
    environment,
    control=(),
    preparation=(),
    forward_output=False,
):
    ready_read, ready_write = ready
    parent_read, parent_write = liveness
    # Until both diagnostic readers exist there is no _Child to settle.
    with ExitStack() as rollback:
        try:
            with ExitStack() as inherited:
                inherited.callback(_close_quietly, ready_write)
                inherited.callback(_close_quietly, parent_read)
                channels = [listener]
                for pair in (control, preparation):
                    if pair:
                        inherited.callback(pair[1].close)
                        channels.append(pair[1])
                process = _popen(
                    command,
                    pass_fds=(ready_write, parent_read),
                    pass_sockets=tuple(channels),
                    environment=environment(),
                    rollback=rollback,
                )
                grace = CORE_SHUTDOWN_SECONDS if role == "Core" else WEB_SHELL_SHUTDOWN_SECONDS
                rollback.callback(_reap_unregistered, process, grace)
            child = _child(
                role,
                process,
                parent_write,
                control=control[0] if control else None,
                record_preparation=preparation[0] if preparation else None,
                forward_output=forward_output,
            )
        except BaseException:
            _close_quietly(ready_read)
            _close_quietly(parent_write)
            for pair in (control, preparation):
                if pair:
                    with suppress(OSError):
                        pair[0].close()
            raise
        rollback.pop_all()
        return child, ready_read


def _spawn_core(
    *,
    spec: CoreLaunchSpec,
    listener: socket.socket,
    shell_port: int,
    installation_id: str,
    supervisor_lifetime_id: str,
    issue_initial_pairing: bool,
    listener_already_active: bool = False,
    development_mode: bool = False,
) -> tuple[_Child, int]:
    listener_already_active = _listener_for_child(listener, listener_already_active)
    ready_read, ready_write = _private_pipe()
    parent_death_read, parent_death_write = _private_pipe()
    control_parent, control_child = socket.socketpair()
    control_parent.set_inheritable(False)
    control_child.set_inheritable(False)
    preparation_parent = preparation_child = None
    if os.name == "posix":
        preparation_parent, preparation_child = socket.socketpair()
        preparation_parent.set_inheritable(False)
        preparation_child.set_inheritable(False)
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
        str(_pipe_argument(ready_write)),
        "--parent-death-fd",
        str(_pipe_argument(parent_death_read)),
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
    if preparation_child is not None:
        command.extend(("--record-preparation-fd", str(preparation_child.fileno())))
    if listener_already_active:
        command.append("--listener-already-active")
    if development_mode:
        command.append("--development-foundation")
    for root in spec.plugin_source_roots:
        command.extend(("--plugin-source-root", str(root)))
    return _spawn_supervised(
        "Core",
        command,
        listener=listener,
        ready=(ready_read, ready_write),
        liveness=(parent_death_read, parent_death_write),
        environment=_core_environment,
        control=(control_parent, control_child),
        preparation=() if preparation_child is None else (preparation_parent, preparation_child),
        forward_output=development_mode,
    )


def _spawn_shell(
    *,
    release: VerifiedWebShellRelease,
    materialized: MaterializedWebShell,
    listener: socket.socket,
    core_origin: str,
    listener_already_active: bool = False,
) -> tuple[_Child, int]:
    listener_already_active = _listener_for_child(listener, listener_already_active)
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
        str(_pipe_argument(ready_write)),
        "--parent-death-fd",
        str(_pipe_argument(parent_death_read)),
        "--core-origin",
        core_origin,
    ]
    if listener_already_active:
        command.append("--listener-already-active")
    del release  # The child receives only the verified materialization and exact coordinates.
    return _spawn_supervised(
        "Shell",
        command,
        listener=listener,
        ready=(ready_read, ready_write),
        liveness=(parent_death_read, parent_death_write),
        environment=lambda: _shell_environment(materialized.root),
    )


def pending_record_preparation(home):
    from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
        load_preparation,
    )

    if os.name != "posix":
        return None
    retained = load_preparation(home)
    if retained is None or retained.phase == "completed" or retained.runtime_ready:
        return None
    return retained


def complete_record_preparation(
    *,
    home,
    plugin_source_roots,
    intent,
    storage_custody,
    listener,
    shell_origin,
    is_alive,
    retained=None,
    recovery_launch_sink=None,
):
    """Monitor a settled handoff. A recovered operation requires a new, explicit resume."""
    from branespace.app.server.features.extensions.plugin_management.preparation_monitor import (
        PreparationMonitor,
        serve_preparation_monitor,
    )
    from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
        retain_preparation,
        update_preparation,
    )
    from branespace.bootstrap.storage.runtime import StorageRuntimeCustody
    from branespace.kernel.domain.domain_records.storage import (
        RecordSchemaPreparationStopped,
        RecordSchemaUnavailable,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if type(storage_custody) is not StorageRuntimeCustody:
        raise RecordSchemaUnavailable("Native record preparation custody is unavailable.")
    recovered = retained is not None
    if retained is None:
        retained = retain_preparation(home, intent, shell_origin=shell_origin)
    if retained.intent != intent or retained.shell_origin != shell_origin:
        raise RecordSchemaUnavailable("The retained preparation belongs to another launch.")
    monitor = PreparationMonitor(
        intent,
        is_alive=is_alive,
        home=home,
        shell_origin=shell_origin,
        recovery_launch_sink=recovery_launch_sink if recovered else None,
    )
    explicit_resume = False
    with serve_preparation_monitor(listener, shell_origin, monitor):
        while True:
            with ExitStack() as owner:
                try:
                    custody = owner.enter_context(storage_custody.maintenance_after_settlement())
                except CoreStorageUnavailable, OSError:
                    # An additional reader may still own a shared lock. Keep the
                    # UI reachable and let a person retry exclusive admission.
                    retained = update_preparation(
                        home, retained, phase="failed", reason="storage_unavailable"
                    )
                else:
                    return _run_monitored_preparation(
                        home,
                        plugin_source_roots,
                        retained,
                        monitor,
                        custody,
                        recovered=recovered,
                        explicit_resume=explicit_resume,
                    )
            monitor.settled("failed", can_resume=True, reason="storage_unavailable")
            if not monitor.wait_for_resume():
                raise RecordSchemaPreparationStopped("Plugin preparation monitoring ended.")
            recovered = False
            explicit_resume = True


def _preparation_failure_reason(error):
    from branespace.kernel.domain.domain_records.storage import (
        RecordSchemaApprovalChanged,
        RecordSchemaUnavailable,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

    if isinstance(error, RecordSchemaApprovalChanged):
        return "approval_changed"
    if isinstance(
        error, (CoreStorageUnavailable, OSError, TransactionAdmissionBusy)
    ) and not isinstance(error, RecordSchemaUnavailable):
        return "storage_unavailable"
    return "schema_unverified"


def _run_monitored_preparation(
    home, roots, retained, monitor, custody, *, recovered, explicit_resume=False
):
    from branespace.app.services.extensions.management.lifecycle.preparation_recovery import (
        inspect_preparation_recovery,
        preparation_runtime_ready,
        update_preparation,
    )
    from branespace.app.services.extensions.management.lifecycle.record_handoff import (
        execute_record_preparation_intent,
    )
    from branespace.kernel.domain.domain_records.storage import (
        RecordSchemaPreparationStopped,
        RecordSchemaUnavailable,
    )

    intent = retained.intent
    arguments = dict(home=home, plugin_source_roots=roots, intent=intent, custody=custody)

    def persist(phase, *, reason=None):
        nonlocal retained
        if retained.phase != phase or (reason and reason != retained.reason):
            retained = update_preparation(home, retained, phase=phase, reason=reason)

    def phase_changed(phase):
        monitor.phase_changed(phase)
        if phase in {"preparing", "activating"}:
            persist(phase)

    attempt = not recovered
    while True:
        reason = None
        inspect_after_error = True
        if attempt:
            try:
                if explicit_resume:
                    persist("preparing")
                monitor.phase_changed("checking")
                disposition = "resumable"
                if explicit_resume:
                    # This check is read-only. If it fails, no new action needs
                    # to be reconciled; a second identical check would add SQL.
                    inspect_after_error = False
                    disposition = inspect_preparation_recovery(**arguments)
                    inspect_after_error = True
                if disposition == "already_activated":
                    outcome = "completed"
                elif disposition == "resumable":
                    persist("preparing")
                    execute_record_preparation_intent(
                        **arguments,
                        progress=monitor.progress,
                        phase_changed=phase_changed,
                        explicit_resume=explicit_resume,
                    )
                    outcome = "completed"
                else:
                    raise RecordSchemaUnavailable("Plugin update recovery is unconfirmed.")
            except RecordSchemaPreparationStopped:
                outcome = "stopped"
            except Exception as error:
                outcome = "failed"
                reason = _preparation_failure_reason(error)
        else:
            outcome = "failed" if retained.phase in {"failed", "activating"} else "stopped"
            reason = retained.reason

        if outcome != "completed" and inspect_after_error:
            # An interrupted activation may have committed. Only its durable
            # owner can supply that proof; never dispatch to discover the answer.
            try:
                if inspect_preparation_recovery(**arguments) == "already_activated":
                    outcome = "completed"
            except Exception as error:
                observed = _preparation_failure_reason(error)
                if observed == "approval_changed":
                    outcome, reason = "failed", observed
                elif outcome == "failed" and reason is None:
                    reason = observed
        reason = (reason or "schema_unverified") if outcome == "failed" else None
        persist(outcome, reason=reason)
        if outcome == "completed":
            monitor.settled("reconnecting")
            return outcome
        try:
            ready = preparation_runtime_ready(home=home, intent=intent, custody=custody) is True
        except Exception:
            ready = False
        if ready:
            # The ordinary Core still checks live admission on startup. Future
            # launches can skip this settled update's offline SQL and proxy.
            update_preparation(home, retained, phase=outcome, runtime_ready=True)
            monitor.settled(outcome, reason=reason)
            return outcome
        monitor.settled(outcome, can_resume=True, reason=reason)
        if not monitor.wait_for_resume():
            # Keep exclusive storage fenced on this exit. Cold startup will read
            # the same protected receipt before trying to start an ordinary Core.
            raise RecordSchemaPreparationStopped("Plugin preparation monitoring ended.")
        explicit_resume = attempt = True
